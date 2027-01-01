package com.growplay.app

import android.annotation.SuppressLint
import android.app.AlertDialog
import android.app.PictureInPictureParams
import android.content.Intent
import android.content.pm.ActivityInfo
import android.graphics.Color
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.content.SharedPreferences
import android.util.Rational
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AppCompatActivity
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import androidx.core.content.ContextCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URLEncoder
import java.net.URL
import java.util.UUID
import java.util.concurrent.Executors

class MainActivity : AppCompatActivity() {

    private val serverHost = BuildConfig.SERVER_HOST

    // Top-level navigations may only stay on these hosts. Everything else is dropped.
    private val allowedHosts = setOf(serverHost, "www.youtube-nocookie.com", "youtube-nocookie.com")

    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private val matchParent = ViewGroup.LayoutParams.MATCH_PARENT

    private lateinit var prefs: android.content.SharedPreferences
    private lateinit var deviceId: String
    private lateinit var root: FrameLayout
    private lateinit var webView: WebView
    private lateinit var offlineView: LinearLayout
    private lateinit var lockOverlay: LinearLayout
    private lateinit var lockText: TextView

    private var currentUrl = ""

    // Phone model shown in the parent panel (e.g. "Google Pixel 7a"). Sent as &label= on the first launch.
    private val deviceLabel: String by lazy {
        val maker = Build.MANUFACTURER.orEmpty().trim()
        val model = Build.MODEL.orEmpty().trim()
        when {
            model.isEmpty() -> maker
            maker.isEmpty() || model.startsWith(maker, ignoreCase = true) -> model
            else -> "$maker $model"
        }
    }

    private fun deviceQuery(): String =
        "device=$deviceId&label=" + URLEncoder.encode(deviceLabel, "UTF-8")
    private var customView: View? = null
    private var customViewCallback: WebChromeClient.CustomViewCallback? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null

    @Volatile private var pendingUpdateUrl: String? = null
    private var playbackActive = false
    private var kioskLocked = false
    private var resumed = false
    private var loadFailed = false

    // Set when a BiometricPrompt succeeds. The stored PIN is only handed to the page inside this window,
    // and a parent is treated as present (not locked out) only inside it.
    @Volatile private var biometricUnlockedUntil = 0L

    private fun parentPresent(): Boolean = SystemClock.elapsedRealtime() <= biometricUnlockedUntil

    // Encrypted at rest with a key held in the Android Keystore. Null if the device can't create it.
    private val securePrefs: SharedPreferences? by lazy {
        try {
            val masterKey = MasterKey.Builder(applicationContext)
                .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
                .build()
            EncryptedSharedPreferences.create(
                applicationContext,
                "growplay_secure",
                masterKey,
                EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
                EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
            )
        } catch (_: Exception) {
            null
        }
    }

    private val screenTimeTick = object : Runnable {
        override fun run() {
            tickScreenTime()
            main.postDelayed(this, 60_000L)
        }
    }

    // ---- Lifecycle -------------------------------------------------------

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = getSharedPreferences("growplay", MODE_PRIVATE)
        deviceId = prefs.getString("device_id", null) ?: UUID.randomUUID().toString().also {
            prefs.edit().putString("device_id", it).apply()
        }
        buildUi()
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                when {
                    customView != null -> exitFullscreenView()
                    webView.canGoBack() -> webView.goBack()
                    !kioskLocked -> finish()
                }
            }
        })
        handleIntent(intent)
        registerNetworkCallback()
        checkApkVersion()
        fetchScreenTimeNow()
    }

    override fun onNewIntent(intent: Intent?) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIntent(intent)
    }

    override fun onResume() {
        super.onResume()
        resumed = true
        webView.onResume()
        main.removeCallbacks(screenTimeTick)
        main.postDelayed(screenTimeTick, 60_000L)
    }

    override fun onPause() {
        super.onPause()
        resumed = false
        main.removeCallbacks(screenTimeTick)
        // Keep playing when the picture-in-picture window is showing.
        if (!playbackActive) webView.onPause()
    }

    override fun onDestroy() {
        networkCallback?.let {
            getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(it)
        }
        main.removeCallbacks(screenTimeTick)
        io.shutdown()
        webView.destroy()
        super.onDestroy()
    }

    override fun onUserLeaveHint() {
        super.onUserLeaveHint()
        if (playbackActive && !kioskLocked && Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            enterPictureInPictureMode(
                PictureInPictureParams.Builder().setAspectRatio(Rational(16, 9)).build()
            )
        }
    }

    // ---- UI --------------------------------------------------------------

    @SuppressLint("SetJavaScriptEnabled")
    private fun buildUi() {
        root = FrameLayout(this).apply { setBackgroundColor(BG) }

        webView = WebView(this).apply {
            setBackgroundColor(BG)
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.mediaPlaybackRequiresUserGesture = false
            settings.useWideViewPort = true
            settings.loadWithOverviewMode = false
            settings.setSupportZoom(false)
            settings.builtInZoomControls = false
            settings.displayZoomControls = false
            settings.textZoom = 100
            settings.userAgentString = settings.userAgentString.replace("; wv", "")
            webViewClient = GrowWebViewClient()
            webChromeClient = GrowChromeClient()
            addJavascriptInterface(GrowPlayBridge(), "GrowPlayBridge")
        }
        root.addView(webView, FrameLayout.LayoutParams(matchParent, matchParent))

        offlineView = buildOfflineView()
        root.addView(offlineView, FrameLayout.LayoutParams(matchParent, matchParent))
        offlineView.visibility = View.GONE

        lockOverlay = buildLockOverlay()
        root.addView(lockOverlay, FrameLayout.LayoutParams(matchParent, matchParent))
        lockOverlay.visibility = View.GONE

        setContentView(root)
    }

    private fun buildOfflineView(): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        gravity = Gravity.CENTER
        setBackgroundColor(SURFACE)
        setPadding(48, 48, 48, 48)
        addView(TextView(context).apply {
            text = "You're offline"
            textSize = 20f
            setTextColor(TEXT)
            gravity = Gravity.CENTER
        })
        addView(TextView(context).apply {
            text = "GrowPlay reconnects automatically when the internet returns."
            setTextColor(MUTED)
            gravity = Gravity.CENTER
        })
        addView(Button(context).apply {
            text = "Retry"
            setOnClickListener { reload() }
        })
    }

    private fun buildLockOverlay(): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        gravity = Gravity.CENTER
        setBackgroundColor(BG)
        setPadding(64, 64, 64, 64)
        addView(TextView(context).apply {
            text = "Time's up for today"
            textSize = 24f
            setTextColor(TEXT)
            gravity = Gravity.CENTER
        })
        lockText = TextView(context).apply {
            setTextColor(MUTED)
            gravity = Gravity.CENTER
        }
        addView(lockText)
        addView(Button(context).apply {
            text = "Parent unlock"
            setOnClickListener { requestParentAuth() }
        })
    }

    // ---- Routing -----------------------------------------------------------

    private fun handleIntent(intent: Intent?) {
        val videoId = when (intent?.action) {
            Intent.ACTION_VIEW -> extractVideoId(intent.data)
            Intent.ACTION_SEND -> intent.getStringExtra(Intent.EXTRA_TEXT)?.let { extractVideoIdFromText(it) }
            else -> null
        }
        currentUrl = if (videoId != null) {
            "https://$serverHost/?${deviceQuery()}&open_video=$videoId"
        } else {
            "https://$serverHost/?${deviceQuery()}"
        }
        webView.loadUrl(currentUrl)
    }

    private fun extractVideoId(raw: Uri?): String? {
        val uri = raw ?: return null
        uri.getQueryParameter("v")?.takeIf { ID_RE.matches(it) }?.let { return it }
        val segments = uri.pathSegments
        if (uri.host == "youtu.be" && segments.isNotEmpty()) {
            return segments[0].takeIf { ID_RE.matches(it) }
        }
        if (segments.size >= 2 && segments[0] == "shorts") {
            return segments[1].takeIf { ID_RE.matches(it) }
        }
        return null
    }

    private fun extractVideoIdFromText(text: String): String? {
        val match = URL_RE.find(text) ?: return null
        return extractVideoId(Uri.parse(match.value))
    }

    private fun reload() {
        offlineView.visibility = View.GONE
        webView.loadUrl(currentUrl)
    }

    // ---- WebView delegates --------------------------------------------------

    private inner class GrowWebViewClient : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val uri = request.url
            val host = uri.host ?: ""
            val allowed = uri.scheme == "https" && host in allowedHosts
            return !allowed // true cancels the navigation (youtube.com, youtu.be, intent://, ...)
        }

        override fun onPageStarted(view: WebView, url: String?, favicon: android.graphics.Bitmap?) {
            loadFailed = false
        }

        // Android calls onPageFinished after a failed main-frame load too, so keep the offline view
        // up when the load failed instead of hiding it straight away.
        override fun onPageFinished(view: WebView, url: String?) {
            offlineView.visibility = if (loadFailed) View.VISIBLE else View.GONE
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (request.isForMainFrame) {
                loadFailed = true
                offlineView.visibility = View.VISIBLE
            }
        }
    }

    private inner class GrowChromeClient : WebChromeClient() {
        override fun onShowCustomView(view: View?, callback: CustomViewCallback?) {
            enterFullscreenView(view, callback)
        }

        override fun onHideCustomView() {
            exitFullscreenView()
        }
    }

    private fun enterFullscreenView(view: View?, callback: WebChromeClient.CustomViewCallback?) {
        if (view == null) return
        if (customView != null) {
            callback?.onCustomViewHidden()
            return
        }
        customView = view
        customViewCallback = callback
        root.addView(view, FrameLayout.LayoutParams(matchParent, matchParent))
        webView.visibility = View.GONE
        requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        WindowInsetsControllerCompat(window, window.decorView).apply {
            hide(WindowInsetsCompat.Type.systemBars())
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        }
    }

    private fun exitFullscreenView() {
        val view = customView ?: return
        root.removeView(view)
        customView = null
        customViewCallback?.onCustomViewHidden()
        customViewCallback = null
        webView.visibility = View.VISIBLE
        requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        WindowInsetsControllerCompat(window, window.decorView).show(WindowInsetsCompat.Type.systemBars())
    }

    // ---- JavaScript bridge ---------------------------------------------------

    inner class GrowPlayBridge {
        @JavascriptInterface
        fun openYouTubeAppSettings() {
            runOnUiThread {
                // Only the parent taps Disable; the official app is never hidden silently.
                startActivity(
                    Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:com.google.android.youtube"))
                )
            }
        }

        @JavascriptInterface
        fun requestParentAuth() {
            runOnUiThread { this@MainActivity.requestParentAuth() }
        }

        @JavascriptInterface
        fun setKioskMode(enabled: Boolean) {
            runOnUiThread { applyKioskMode(enabled) }
        }

        @JavascriptInterface
        fun setPlaybackActive(active: Boolean) {
            runOnUiThread { applyPlaybackActive(active) }
        }

        /** Called by the page after the parent has typed the PIN and the server accepted it. */
        @JavascriptInterface
        fun saveParentPin(pin: String) {
            if (pin.length !in 4..64) return
            securePrefs?.edit()?.putString(PREF_PARENT_PIN, pin)?.apply()
        }

        /** Returns the stored PIN only within BIOMETRIC_WINDOW_MS of a successful biometric prompt. */
        @JavascriptInterface
        fun getParentPin(): String {
            if (SystemClock.elapsedRealtime() > biometricUnlockedUntil) return ""
            return securePrefs?.getString(PREF_PARENT_PIN, "") ?: ""
        }

        /** Forget the stored PIN, e.g. after the parent changed it on the server. */
        @JavascriptInterface
        fun clearParentPin() {
            securePrefs?.edit()?.remove(PREF_PARENT_PIN)?.apply()
        }

        @JavascriptInterface
        fun openCastSettings() {
            runOnUiThread {
                try {
                    startActivity(Intent(Settings.ACTION_CAST_SETTINGS))
                } catch (_: Exception) {
                    Toast.makeText(this@MainActivity, "Cast settings are not available here.", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    private fun applyPlaybackActive(active: Boolean) {
        playbackActive = active
        if (active) {
            window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        } else {
            window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        }
    }

    private fun applyKioskMode(enabled: Boolean) {
        kioskLocked = enabled
        try {
            if (enabled) startLockTask() else stopLockTask()
        } catch (_: Exception) {
            // App pinning is not allowed on this device or the task is already in that state.
        }
    }

    // ---- Parent unlock ---------------------------------------------------------

    private fun requestParentAuth() {
        val authenticators = BiometricManager.Authenticators.BIOMETRIC_STRONG or
            BiometricManager.Authenticators.DEVICE_CREDENTIAL
        if (BiometricManager.from(this).canAuthenticate(authenticators) != BiometricManager.BIOMETRIC_SUCCESS) {
            Toast.makeText(this, "Set a screen lock on this phone to use parent unlock.", Toast.LENGTH_LONG).show()
            return
        }
        val prompt = BiometricPrompt(
            this,
            ContextCompat.getMainExecutor(this),
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    onParentUnlocked()
                }
            }
        )
        val info = BiometricPrompt.PromptInfo.Builder()
            .setTitle("Parent unlock")
            .setSubtitle("Confirm to open the parent settings")
            .setAllowedAuthenticators(authenticators)
            .build()
        prompt.authenticate(info)
    }

    private fun onParentUnlocked() {
        biometricUnlockedUntil = SystemClock.elapsedRealtime() + BIOMETRIC_WINDOW_MS
        lockOverlay.visibility = View.GONE
        webView.evaluateJavascript("window.onNativeParentAuth && window.onNativeParentAuth(true);", null)
        pendingUpdateUrl?.let { showUpdateDialog(it) }
    }

    // ---- Screen time and bedtime -------------------------------------------------

    private fun fetchScreenTimeNow() {
        io.execute {
            // The label is sent here too: this request can run before the page creates the device.
            val status = httpJson("GET", "/api/screen-time?${deviceQuery()}", null)
            main.post { applyScreenStatus(status) }
        }
    }

    private fun tickScreenTime() {
        if (!resumed) return
        io.execute {
            val body = JSONObject().put("device", deviceId).put("delta_minutes", 1).toString()
            val status = httpJson("POST", "/api/screen-time", body)
            main.post { applyScreenStatus(status) }
        }
    }

    private fun applyScreenStatus(status: JSONObject?) {
        if (status == null) return
        val reason = status.optString("reason")
        // A parent in the panel is not locked out by time limits or bedtime. A parent's own lock always applies.
        val locked = status.optBoolean("locked", false) &&
            !(parentPresent() && reason != "parent_lock")
        lockText.text = when (reason) {
            "bedtime" -> "It's bedtime. See you tomorrow!"
            "parent_lock" -> "Your parent has paused GrowPlay for now."
            else -> "You've used today's screen time. See you tomorrow!"
        }
        lockOverlay.visibility = if (locked) View.VISIBLE else View.GONE
        if (locked) {
            applyPlaybackActive(false)
            webView.evaluateJavascript("window.__growPause && window.__growPause();", null)
        }
    }

    // ---- Network -----------------------------------------------------------------

    private fun registerNetworkCallback() {
        val manager = getSystemService(ConnectivityManager::class.java)
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                main.post { if (offlineView.visibility == View.VISIBLE) reload() }
            }
        }
        manager.registerNetworkCallback(
            NetworkRequest.Builder().addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET).build(),
            callback
        )
        networkCallback = callback
    }

    private fun httpJson(method: String, path: String, body: String?): JSONObject? {
        return try {
            val conn = URL("https://$serverHost$path").openConnection() as HttpURLConnection
            conn.requestMethod = method
            conn.connectTimeout = 10_000
            conn.readTimeout = 15_000
            conn.setRequestProperty("Accept", "application/json")
            if (body != null) {
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/json")
                conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
            }
            if (conn.responseCode !in 200..299) {
                conn.disconnect()
                null
            } else {
                JSONObject(conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() })
            }
        } catch (_: Exception) {
            null
        }
    }

    // ---- APK update check (shown only after parent unlock) ----------------------

    private fun checkApkVersion() {
        io.execute {
            val info = httpJson("GET", "/api/apk/version", null) ?: return@execute
            val code = info.optInt("version_code", 0)
            val url = info.optString("apk_url", "")
            if (code > BuildConfig.VERSION_CODE && url.startsWith("https://")) {
                pendingUpdateUrl = url
            }
        }
    }

    private fun showUpdateDialog(url: String) {
        pendingUpdateUrl = null
        AlertDialog.Builder(this)
            .setTitle("Update available")
            .setMessage("A newer GrowPlay build is ready.")
            .setPositiveButton("Download") { _, _ -> startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) }
            .setNegativeButton("Later", null)
            .show()
    }

    companion object {
        private val ID_RE = Regex("[A-Za-z0-9_-]{11}")
        private val URL_RE = Regex("https?://[^\\s]+")
        private val BG = Color.parseColor("#0b1120")
        private val SURFACE = Color.parseColor("#1e293b")
        private val TEXT = Color.parseColor("#e2e8f0")
        private val MUTED = Color.parseColor("#94a3b8")
        private const val PREF_PARENT_PIN = "parent_pin"
        private const val BIOMETRIC_WINDOW_MS = 5 * 60_000L
    }
}
