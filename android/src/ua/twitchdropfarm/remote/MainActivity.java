package ua.twitchdropfarm.remote;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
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
import android.widget.ScrollView;
import android.widget.TextView;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONObject;

/** Одноразове прив’язування; надалі лише ключ власного пристрою в Keystore. */
public final class MainActivity extends Activity {
    private WebView web;
    private ScrollView formHost;
    private EditText pairing, deviceName;
    private TextView error;
    private Button pairButton, forgetButton;
    private ProgressBar progress;
    private SecureStore secureStore;
    private JSONObject connection = new JSONObject();
    private String origin = "";
    private final ExecutorService network = Executors.newSingleThreadExecutor();
    private final Handler timer = new Handler(Looper.getMainLooper());
    private boolean foreground, busy, editing = true, loaded;
    private int generation;
    private final Runnable refresh = () -> { if (foreground && !editing) reconnect(); };

    private static final int PAGE = Color.rgb(15,14,20), FIELD = Color.rgb(33,31,43),
            TEXT = Color.rgb(237,235,245), MUTED = Color.rgb(165,161,184), ACCENT = Color.rgb(145,71,255);
    private LinearLayout root;
    private TextView header;
    private int dp(int value) { return (int)(value * getResources().getDisplayMetrics().density); }
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        secureStore = new SecureStore(this);
        root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(PAGE);
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars());
                view.setPadding(side()+bars.left, bars.top, side()+bars.right, bars.bottom);
            } else {
                view.setPadding(side(), insets.getSystemWindowInsetTop(), side(),
                    insets.getSystemWindowInsetBottom());
            }
            return insets;
        });
        header = label(R.string.app_name);
        header.setTextSize(22);
        header.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
        header.setTextColor(TEXT);
        header.setPadding(0, dp(20), 0, dp(8));
        root.addView(header);
        LinearLayout form = new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        form.addView(label(R.string.pair_hint));
        form.addView(label(R.string.pair_code));
        pairing = field(R.string.pair_code);
        pairing.setSingleLine(false);
        pairing.setMinLines(2);
        pairing.setMaxLines(4);
        form.addView(pairing);
        form.addView(label(R.string.device_name));
        deviceName = field(R.string.device_name);
        String model = (Build.MANUFACTURER + " " + Build.MODEL).trim();
        deviceName.setText(model.substring(0, Math.min(model.length(), 64)));
        form.addView(deviceName);
        pairButton = new Button(this);
        pairButton.setText(R.string.pair_connect);
        dress(pairButton, ACCENT);
        pairButton.setOnClickListener(view -> pair());
        form.addView(pairButton, spaced());
        Button retry = new Button(this);
        retry.setText(R.string.retry_connection);
        dress(retry, FIELD);
        retry.setOnClickListener(view -> reconnect());
        form.addView(retry, spaced());
        Button forget = new Button(this);
        forgetButton = forget;
        forget.setText(R.string.forget);
        dress(forget, FIELD);
        forget.setOnClickListener(view -> {
            generation++;
            timer.removeCallbacks(refresh);
            secureStore.clear();
            connection = new JSONObject();
            origin = "";
            pairing.setText("");
            CookieManager.getInstance().removeAllCookies(null);
            web.stopLoading();
            web.loadUrl("about:blank");
            loaded = false;
            showSetup();
            error.setText(R.string.forgotten);
        });
        form.addView(forget, spaced());
        error = label(R.string.pair_hint);
        error.setText("");
        error.setTextColor(Color.rgb(255,107,107));
        error.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        form.addView(error);
        formHost = new ScrollView(this);
        formHost.addView(form);
        root.addView(formHost, new LinearLayout.LayoutParams(-1,0,1));
        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(100);
        root.addView(progress, new LinearLayout.LayoutParams(-1,dp(3)));
        web = new WebView(this);
        web.setBackgroundColor(PAGE);
        WebSettings settings = web.getSettings();
        settings.setUserAgentString("TwitchDropFarmRemote/1.5.2");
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
                Uri target = request.getUrl();
                if ("tdfremote".equals(target.getScheme()) && "setup".equals(target.getHost())
                        && request.hasGesture()) {
                    showSetup();
                    return true;
                }
                return !PanelAddress.sameOrigin(origin, target.toString());
            }
            @Override public void onReceivedSslError(WebView view, SslErrorHandler handler, SslError problem) {
                handler.cancel();
                showSetup();
                error.setText(R.string.ssl_error);
            }
            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError problem) {
                if (request.isForMainFrame() && !origin.isEmpty()) {
                    loaded = false;
                    error.setText(R.string.connection_error);
                    if (!editing) timer.postDelayed(refresh, 1000);
                }
            }
        });
        root.addView(web, new LinearLayout.LayoutParams(-1,0,1));
        setContentView(root);
        showSetup();
        try {
            JSONObject saved = secureStore.load();
            if (RemoteClient.valid(saved)) { connection = saved; editing = false; }
            else if (saved.length() != 0) {
                // Міграція прибирає з телефона токен старого Telegram-способу.
                secureStore.clear();
                CookieManager.getInstance().removeAllCookies(null);
                error.setText(R.string.pair_required);
            }
        } catch (Exception problem) { error.setText(R.string.storage_error); }
        receiveInvitation(getIntent());
    }
    /** Панель має власну шапку, тож нативна лишається тільки на екрані прив'язки. */
    private void showPanel(boolean visible) {
        header.setVisibility(visible ? View.GONE : View.VISIBLE);
        formHost.setVisibility(visible ? View.GONE : View.VISIBLE);
        web.setVisibility(visible ? View.VISIBLE : View.GONE);
        root.requestApplyInsets();
    }
    private int side() { return web != null && web.getVisibility() == View.VISIBLE ? 0 : dp(16); }
    private android.graphics.drawable.GradientDrawable rounded(int colour) {
        android.graphics.drawable.GradientDrawable shape = new android.graphics.drawable.GradientDrawable();
        shape.setColor(colour);
        shape.setCornerRadius(dp(12));
        return shape;
    }
    private void dress(Button button, int colour) {
        button.setAllCaps(false);
        button.setTextColor(Color.WHITE);
        button.setTextSize(16);
        button.setMinHeight(dp(50));
        button.setBackground(new android.graphics.drawable.RippleDrawable(
                android.content.res.ColorStateList.valueOf(Color.argb(60,255,255,255)), rounded(colour), null));
    }
    private LinearLayout.LayoutParams spaced() {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
        params.topMargin = dp(12);
        return params;
    }
    private TextView label(int text) {
        TextView result = new TextView(this);
        result.setText(text);
        result.setTextSize(16);
        result.setTextColor(MUTED);
        result.setPadding(0, dp(8), 0, dp(6));
        return result;
    }
    private EditText field(int label) {
        EditText input = new EditText(this);
        input.setSingleLine(true);
        input.setTextColor(TEXT);
        input.setHintTextColor(MUTED);
        input.setBackground(rounded(FIELD));
        input.setPadding(dp(14), dp(12), dp(14), dp(12));
        input.setHint(label);
        input.setContentDescription(getString(label));
        input.setInputType(android.text.InputType.TYPE_CLASS_TEXT
                | android.text.InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        input.setSaveEnabled(false);
        input.setFilters(new android.text.InputFilter[] {
                new android.text.InputFilter.LengthFilter(label == R.string.pair_code ? 512 : 64)});
        if (Build.VERSION.SDK_INT >= 26)
            input.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        return input;
    }
    private void showSetup() {
        generation++;
        editing = true;
        timer.removeCallbacks(refresh);
        showPanel(false);
        progress.setVisibility(View.GONE);
    }
    private void receiveInvitation(Intent intent) {
        Uri data = intent == null ? null : intent.getData();
        if (data != null && "tdfremote".equals(data.getScheme()) && "pair".equals(data.getHost())) {
            String code = data.getQueryParameter("code");
            showSetup();
            if (PairingCode.parse(code) != null) pairing.setText(code);
            else error.setText(R.string.invalid_pairing);
            intent.setData(null);
        }
    }
    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        receiveInvitation(intent);
    }
    private void pair() {
        PairingCode code = PairingCode.parse(pairing.getText().toString());
        String name = deviceName.getText().toString().trim();
        if (code == null || name.isEmpty() || name.length() > 64) {
            error.setText(R.string.invalid_pairing); return;
        }
        if (busy || !foreground) return;
        busy = true;
        pairButton.setEnabled(false);
        forgetButton.setEnabled(false);
        error.setText(R.string.pairing);
        final int ticket = ++generation;
        network.execute(() -> {
            try {
                JSONObject saved = RemoteClient.pair(code, name);
                // Зберігаємо виданий ключ навіть коли Activity вже призупинена:
                // одноразовий код на сервері вже використаний.
                secureStore.save(saved);
                runOnUiThread(() -> {
                    connection = saved;
                    pairing.setText("");
                    busy = false;
                    pairButton.setEnabled(true);
                    forgetButton.setEnabled(true);
                    if (ticket == generation && foreground) reconnect();
                });
            } catch (Exception problem) {
                runOnUiThread(() -> {
                    busy = false;
                    pairButton.setEnabled(true);
                    forgetButton.setEnabled(true);
                    if (foreground) error.setText(R.string.pair_failed);
                });
            }
        });
    }
    private void reconnect() {
        if (busy || !foreground) return;
        if (!RemoteClient.valid(connection)) {
            try {
                JSONObject saved = secureStore.load();
                if (RemoteClient.valid(saved)) connection = saved;
            } catch (Exception storage) { showSetup(); error.setText(R.string.storage_error); return; }
        }
        if (!RemoteClient.valid(connection)) { showSetup(); error.setText(R.string.pair_required); return; }
        busy = true;
        editing = false;
        forgetButton.setEnabled(false);
        timer.removeCallbacks(refresh);
        final int ticket = ++generation;
        final String url = connection.optString("url");
        final JSONObject saved = connection;
        final boolean wasLoaded = loaded;
        final String cookie = CookieManager.getInstance().getCookie(url);
        error.setText(R.string.searching);
        network.execute(() -> {
            try {
                JSONObject session = RemoteClient.connect(saved, cookie);
                final String updatedUrl = session.getString("url");
                final JSONObject updated = new JSONObject(saved.toString()).put("url", updatedUrl);
                if (!url.equals(updatedUrl)) {
                    secureStore.save(updated);
                }
                final String newCookie = session.optString("_cookie", null);
                runOnUiThread(() -> {
                    if (ticket != generation || !foreground) return;
                    connection = updated;
                    origin = updatedUrl;
                    error.setText("");
                    showPanel(true);
                    ((InputMethodManager)getSystemService(INPUT_METHOD_SERVICE))
                            .hideSoftInputFromWindow(pairing.getWindowToken(), 0);
                    Runnable open = () -> {
                        if (ticket != generation || !foreground) return;
                        if (newCookie != null || !wasLoaded) web.loadUrl(updatedUrl + "/");
                        loaded = true;
                    };
                    if (newCookie != null)
                        CookieManager.getInstance().setCookie(updatedUrl, newCookie, success -> {
                            if (success) open.run();
                            else { showSetup(); error.setText(R.string.connection_error); }
                        });
                    else open.run();
                });
            } catch (Exception problem) {
                final boolean revoked = problem instanceof RemoteClient.HttpFailure
                        && ((RemoteClient.HttpFailure)problem).status == 401;
                runOnUiThread(() -> {
                    if (ticket == generation && foreground) {
                        showPanel(false);
                        error.setText(revoked ? R.string.device_revoked : R.string.connection_error);
                        if (revoked) { editing = true; CookieManager.getInstance().removeAllCookies(null); }
                    }
                });
            } finally {
                runOnUiThread(() -> {
                    busy = false;
                    forgetButton.setEnabled(true);
                    if (foreground && !editing) timer.postDelayed(refresh, 45000);
                });
            }
        });
    }
    @Override public void onBackPressed() {
        if (web.getVisibility() == View.VISIBLE && web.canGoBack()) web.goBack();
        else if (web.getVisibility() == View.VISIBLE) showSetup();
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
        if (!editing) reconnect();
    }
    @Override public void onDestroy() {
        generation++;
        timer.removeCallbacksAndMessages(null);
        network.shutdownNow();
        web.destroy();
        super.onDestroy();
    }
}
