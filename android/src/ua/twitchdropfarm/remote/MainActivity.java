package ua.twitchdropfarm.remote;

import android.app.Activity;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.http.SslError;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.WindowInsets;
import android.view.inputmethod.InputMethodManager;
import android.webkit.CookieManager;
import android.webkit.SslErrorHandler;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.ScrollView;
import android.os.Handler;
import android.os.Looper;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONObject;

/** Клієнт панелі з прямим пошуком адреси та ключем у Keystore. */
public final class MainActivity extends Activity {
    private WebView web;
    private LinearLayout form;
    private ScrollView formHost;
    private EditText address;
    private TextView error;
    private ProgressBar progress;
    private String origin = "";
    private SharedPreferences preferences;
    private EditText tokenField, chatField;
    private SecureStore secureStore;
    private final ExecutorService network = Executors.newSingleThreadExecutor();
    private final Handler timer = new Handler(Looper.getMainLooper());
    private boolean foreground, busy, automatic, editing = true, loaded;
    private int generation;
    private final Runnable refresh = () -> { if (foreground && automatic && !editing) discover(false); };

    private int dp(int value) { return (int)(value * getResources().getDisplayMetrics().density); }
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        preferences = getSharedPreferences("panel", MODE_PRIVATE);
        secureStore = new SecureStore(this);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.rgb(17,16,21));
        root.setPadding(dp(16),dp(12),dp(16),dp(8));
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars());
                view.setPadding(dp(16)+bars.left, dp(8)+bars.top, dp(16)+bars.right, bars.bottom);
            } else {
                view.setPadding(dp(16), insets.getSystemWindowInsetTop(), dp(16),
                    insets.getSystemWindowInsetBottom());
            }
            return insets;
        });
        LinearLayout header = new LinearLayout(this);
        header.setGravity(android.view.Gravity.CENTER_VERTICAL);
        TextView title = new TextView(this);
        title.setText(R.string.app_name);
        title.setTextSize(18);
        title.setTextColor(Color.WHITE);
        header.addView(title, new LinearLayout.LayoutParams(0,dp(56),1));
        Button change = new Button(this);
        change.setText(R.string.settings);
        change.setOnClickListener(view -> showAddress());
        header.addView(change);
        root.addView(header);
        form = new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        TextView hint = new TextView(this);
        hint.setText(R.string.hint);
        hint.setTextColor(Color.rgb(205,199,217));
        hint.setTextSize(16);
        form.addView(hint);
        tokenField = field(R.string.bot_token, true);
        chatField = field(R.string.chat_id, false);
        chatField.setInputType(android.text.InputType.TYPE_CLASS_NUMBER);
        form.addView(tokenField);
        form.addView(chatField);
        Button find = new Button(this);
        find.setText(R.string.auto_connect);
        find.setOnClickListener(view -> discover(true));
        form.addView(find);
        Button forget = new Button(this);
        forget.setText(R.string.forget);
        forget.setOnClickListener(view -> {
            generation++;
            timer.removeCallbacks(refresh);
            automatic = false;
            secureStore.clear();
            tokenField.setText("");
            chatField.setText("");
            CookieManager.getInstance().removeAllCookies(null);
            web.stopLoading();
            web.loadUrl("about:blank");
            loaded = false;
            error.setText("");
        });
        form.addView(forget);
        address = new EditText(this);
        address.setSingleLine(true);
        address.setTextColor(Color.WHITE);
        address.setHintTextColor(Color.LTGRAY);
        address.setHint("https://…tunnl.gg");
        address.setInputType(android.text.InputType.TYPE_CLASS_TEXT
                | android.text.InputType.TYPE_TEXT_VARIATION_URI);
        address.setText(preferences.getString("url", ""));
        address.setContentDescription(getString(R.string.address));
        form.addView(address);
        Button connect = new Button(this);
        connect.setText(R.string.connect);
        connect.setOnClickListener(view -> connect());
        form.addView(connect);
        error = new TextView(this);
        error.setTextColor(Color.rgb(255,180,169));
        error.setTextSize(16);
        error.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        form.addView(error);
        formHost = new ScrollView(this);
        formHost.addView(form);
        root.addView(formHost, new LinearLayout.LayoutParams(-1,0,1));
        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(100);
        root.addView(progress, new LinearLayout.LayoutParams(-1,dp(3)));
        web = new WebView(this);
        web.setBackgroundColor(Color.rgb(17,16,21));
        WebSettings settings = web.getSettings();
        settings.setUserAgentString("TwitchDropFarmRemote/1.3.2");
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setSupportMultipleWindows(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        if (Build.VERSION.SDK_INT >= 26) settings.setSafeBrowsingEnabled(true);
        WebView.setWebContentsDebuggingEnabled(false);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
        web.setWebChromeClient(new WebChromeClient() {
            @Override public void onProgressChanged(WebView view, int percent) {
                progress.setProgress(percent);
                progress.setVisibility(percent == 100 ? View.GONE : View.VISIBLE);
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return !PanelAddress.sameOrigin(origin, request.getUrl().toString());
            }
            @Override public void onReceivedSslError(WebView view, SslErrorHandler handler, SslError problem) {
                handler.cancel();
                showAddress();
                error.setText(R.string.ssl_error);
            }
            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError problem) {
                if (request.isForMainFrame()) {
                    error.setText(R.string.connection_error);
                    if (!automatic) showAddress();
                    else timer.postDelayed(refresh, 1000);
                }
            }
        });
        root.addView(web, new LinearLayout.LayoutParams(-1,0,1));
        setContentView(root);
        showAddress();
        try {
            JSONObject saved = secureStore.load();
            tokenField.setText(saved.optString("token"));
            chatField.setText(saved.optString("chat"));
            if (!saved.optString("token").isEmpty()) { automatic = true; editing = false; }
        } catch (Exception problem) {
            error.setText(R.string.storage_error);
        }
    }
    private EditText field(int label, boolean secret) {
        EditText input = new EditText(this);
        input.setSingleLine(true);
        input.setTextColor(Color.WHITE);
        input.setHintTextColor(Color.LTGRAY);
        input.setHint(label);
        input.setContentDescription(getString(label));
        input.setInputType(android.text.InputType.TYPE_CLASS_TEXT | (secret
                ? android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD
                : android.text.InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS));
        input.setSaveEnabled(false);
        if (Build.VERSION.SDK_INT >= 26)
            input.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        return input;
    }
    private void showAddress() {
        generation++;
        editing = true;
        timer.removeCallbacks(refresh);
        formHost.setVisibility(View.VISIBLE);
        web.setVisibility(View.GONE);
        progress.setVisibility(View.GONE);
    }
    private void connect() {
        String normalized = PanelAddress.normalize(address.getText().toString());
        if (normalized == null) {
            error.setText(R.string.invalid_address);
            return;
        }
        origin = normalized;
        automatic = false;
        editing = false;
        generation++;
        preferences.edit().putString("url", origin).apply();
        ((InputMethodManager)getSystemService(INPUT_METHOD_SERVICE))
                .hideSoftInputFromWindow(address.getWindowToken(), 0);
        error.setText("");
        formHost.setVisibility(View.GONE);
        web.setVisibility(View.VISIBLE);
        web.loadUrl(origin + "/");
    }
    private void discover(boolean save) {
        if (busy || !foreground) return;
        busy = true;
        timer.removeCallbacks(refresh);
        final int ticket = ++generation;
        final String token = tokenField.getText().toString().trim();
        final String chat = chatField.getText().toString().trim();
        final String oldOrigin = origin;
        final boolean wasLoaded = loaded;
        if (save) { automatic = true; editing = false; error.setText(R.string.searching); }
        network.execute(() -> {
            try {
                DiscoveryClient.Connection connection = DiscoveryClient.discover(token, chat);
                boolean valid = false;
                String cookie = null;
                if (connection.url.equals(oldOrigin) && wasLoaded) {
                    try {
                        DiscoveryClient.request(connection.url + "/api/state", null,
                                CookieManager.getInstance().getCookie(connection.url));
                        valid = true;
                    } catch (Exception expired) {
                        // Застарілу сесію замінить нове сполучення за чинним кодом.
                    }
                }
                if (!valid) {
                    JSONObject pair = DiscoveryClient.request(connection.url + "/api/pair",
                            new JSONObject().put("code", connection.code), null);
                    cookie = pair.getString("_cookie");
                }
                final String sessionCookie = cookie;
                runOnUiThread(() -> {
                    if (ticket != generation || !foreground) return;
                    if (save) {
                        try { secureStore.save(token, chat); }
                        catch (Exception storage) {
                            showAddress(); error.setText(R.string.storage_error); return;
                        }
                    }
                    origin = connection.url;
                    address.setText(origin);
                    error.setText("");
                    formHost.setVisibility(View.GONE);
                    web.setVisibility(View.VISIBLE);
                    Runnable open = () -> {
                        if (ticket != generation || !foreground) return;
                        if (sessionCookie != null || !loaded) web.loadUrl(origin + "/");
                        loaded = true;
                    };
                    if (sessionCookie != null)
                        CookieManager.getInstance().setCookie(origin, sessionCookie, success -> {
                            if (success) open.run();
                            else { showAddress(); error.setText(R.string.connection_error); }
                        });
                    else open.run();
                });
            } catch (Exception problem) {
                // Повідомлення винятку може містити URL із токеном: не показувати й не логувати.
                runOnUiThread(() -> {
                    if (ticket == generation && foreground) {
                        formHost.setVisibility(View.VISIBLE);
                        web.setVisibility(View.GONE);
                        error.setText(R.string.discovery_error);
                    }
                });
            } finally {
                runOnUiThread(() -> {
                    busy = false;
                    if (foreground && automatic && !editing) timer.postDelayed(refresh, 45000);
                });
            }
        });
    }
    @Override public void onBackPressed() {
        if (web.getVisibility() == View.VISIBLE && web.canGoBack()) web.goBack();
        else if (web.getVisibility() == View.VISIBLE) showAddress();
        else super.onBackPressed();
    }
    @Override public void onPause() {
        foreground = false;
        generation++;
        timer.removeCallbacks(refresh);
        web.onPause();
        CookieManager.getInstance().flush();
        super.onPause();
    }
    @Override public void onResume() {
        super.onResume();
        foreground = true;
        if (web != null) web.onResume();
        if (automatic && !editing) discover(false);
    }
    @Override public void onDestroy() {
        generation++;
        timer.removeCallbacksAndMessages(null);
        network.shutdownNow();
        web.destroy();
        super.onDestroy();
    }
}
