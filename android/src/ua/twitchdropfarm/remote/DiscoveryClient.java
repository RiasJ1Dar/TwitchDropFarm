package ua.twitchdropfarm.remote;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

/** Лише прямий HTTPS Bot API; getUpdates і Telegram-клієнт не використовуються. */
final class DiscoveryClient {
    static final class Connection {
        final String url, code;
        Connection(String url, String code) { this.url = url; this.code = code; }
    }
    static JSONObject request(String url, JSONObject body, String cookie) throws Exception {
        HttpURLConnection http = (HttpURLConnection)new URL(url).openConnection();
        http.setInstanceFollowRedirects(false);
        http.setConnectTimeout(10000);
        http.setReadTimeout(10000);
        http.setRequestProperty("Accept", "application/json");
        if (cookie != null) http.setRequestProperty("Cookie", cookie);
        try {
            if (body != null) {
                http.setRequestMethod("POST");
                http.setDoOutput(true);
                http.setRequestProperty("Content-Type", "application/json");
                URL target = new URL(url);
                http.setRequestProperty("Origin", target.getProtocol() + "://" + target.getAuthority());
                byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
                http.setFixedLengthStreamingMode(bytes.length);
                try (java.io.OutputStream out = http.getOutputStream()) { out.write(bytes); }
            }
            if (http.getResponseCode() != 200) throw new java.io.IOException("HTTP failure");
            ByteArrayOutputStream result = new ByteArrayOutputStream();
            try (InputStream stream = http.getInputStream()) {
                byte[] buffer = new byte[4096];
                int size;
                while ((size = stream.read(buffer)) != -1) {
                    if (result.size() + size > 1048576) throw new java.io.IOException("Response too large");
                    result.write(buffer, 0, size);
                }
            }
            JSONObject json = new JSONObject(new String(result.toByteArray(), StandardCharsets.UTF_8));
            String setCookie = http.getHeaderField("Set-Cookie");
            if (setCookie != null) json.put("_cookie", setCookie);
            return json;
        } finally { http.disconnect(); }
    }
    private static JSONObject api(String token, String method, JSONObject body) throws Exception {
        JSONObject response = request("https://api.telegram.org/bot" + token + "/" + method, body, null);
        if (!response.optBoolean("ok")) throw new java.io.IOException("Bot API rejected credentials");
        return response.getJSONObject("result");
    }
    static Connection discover(String token, String chatId) throws Exception {
        if (!token.matches("[0-9]{5,20}:[A-Za-z0-9_-]{20,100}") || !chatId.matches("[1-9][0-9]{0,18}"))
            throw new IllegalArgumentException("Invalid credentials");
        long owner = api(token, "getMe", new JSONObject()).getLong("id");
        JSONObject chat = api(token, "getChat", new JSONObject().put("chat_id", chatId));
        if (!"private".equals(chat.optString("type")) || !chatId.equals(chat.get("id").toString()))
            throw new java.io.IOException("Private chat required");
        JSONObject message = chat.getJSONObject("pinned_message");
        if (message.getJSONObject("from").getLong("id") != owner)
            throw new java.io.IOException("Untrusted publisher");
        String text = message.getString("text");
        String marker = "TDF_REMOTE_V1 ";
        if (!text.startsWith(marker)) throw new java.io.IOException("Discovery record missing");
        JSONObject record = new JSONObject(text.substring(marker.length()));
        long expires = record.getLong("expires"), now = System.currentTimeMillis() / 1000;
        if (expires <= now || expires > now + 180) throw new java.io.IOException("Panel offline");
        String url = PanelAddress.normalize(record.getString("url"));
        String code = record.getString("code");
        if (url == null || !url.startsWith("https://") || !code.matches("[A-Za-z0-9_-]{16,128}"))
            throw new java.io.IOException("Invalid discovery record");
        return new Connection(url, code);
    }
}
