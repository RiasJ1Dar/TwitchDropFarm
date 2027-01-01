package ua.twitchdropfarm.remote;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import android.util.Base64;
import java.security.MessageDigest;
import java.util.Arrays;
import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import org.json.JSONObject;

/** HTTPS лише до адреси, явно прив’язаної користувачем. */
final class RemoteClient {
    static final class HttpFailure extends java.io.IOException {
        final int status;
        HttpFailure(int status) { super("HTTP failure"); this.status = status; }
    }
    static JSONObject request(String url, JSONObject body, String cookie, String credential)
            throws Exception {
        HttpURLConnection http = (HttpURLConnection)new URL(url).openConnection();
        http.setInstanceFollowRedirects(false);
        http.setConnectTimeout(10000);
        http.setReadTimeout(10000);
        http.setRequestProperty("Accept", "application/json");
        http.setRequestProperty("User-Agent", "TwitchDropFarmRemote/1.5.2");
        http.setRequestProperty("tunnl-skip-browser-warning", "1");
        if (cookie != null) http.setRequestProperty("Cookie", cookie);
        if (credential != null) http.setRequestProperty("Authorization", "Bearer " + credential);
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
            int status = http.getResponseCode();
            if (status != 200) throw new HttpFailure(status);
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
    static JSONObject pair(PairingCode code, String name) throws Exception {
        JSONObject response = request(code.url + "/api/device/pair",
                new JSONObject().put("code", code.code).put("name", name), null, null);
        String id = response.getString("id"), token = response.getString("token");
        if (!id.matches("[A-Za-z0-9_-]{16}") || !token.matches("[A-Za-z0-9_-]{43}"))
            throw new java.io.IOException("Invalid device credentials");
        String relayKey = response.getString("relay_key");
        if (!relayKey.matches("[A-Za-z0-9_-]{43}"))
            throw new java.io.IOException("Invalid discovery key");
        return new JSONObject().put("url", code.url).put("id", id).put("token", token)
                .put("relay_key", relayKey);
    }
    static boolean valid(JSONObject saved) {
        String url = PanelAddress.normalize(saved.optString("url"));
        return url != null && url.startsWith("https://") && url.equals(saved.optString("url"))
                && saved.optString("id").matches("[A-Za-z0-9_-]{16}")
                && saved.optString("token").matches("[A-Za-z0-9_-]{43}")
                && saved.optString("relay_key").matches("[A-Za-z0-9_-]{43}");
    }
    static String resolve(JSONObject saved) throws Exception {
        String relayKey = saved.getString("relay_key");
        byte[] digest = MessageDigest.getInstance("SHA-256").digest(
                relayKey.getBytes(StandardCharsets.US_ASCII));
        StringBuilder topic = new StringBuilder();
        for (byte item : digest) topic.append(String.format(java.util.Locale.ROOT, "%02x", item & 255));
        JSONObject envelope = request("https://ntfy.sh/" + topic + "/json?poll=1&since=latest",
                null, null, null);
        String message = envelope.getString("message");
        if (!"message".equals(envelope.optString("event"))
                || !message.startsWith("TDFR1.") || message.length() > 2048)
            throw new java.io.IOException("Invalid address record");
        byte[] data = Base64.decode(message.substring(6), Base64.URL_SAFE | Base64.NO_WRAP);
        if (data.length < 28) throw new java.io.IOException("Invalid ciphertext");
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE,
                new SecretKeySpec(Base64.decode(relayKey, Base64.URL_SAFE | Base64.NO_WRAP), "AES"),
                new GCMParameterSpec(128, Arrays.copyOfRange(data, 0, 12)));
        cipher.updateAAD("TwitchDropFarm/remote/v1".getBytes(StandardCharsets.US_ASCII));
        JSONObject record = new JSONObject(new String(cipher.doFinal(
                Arrays.copyOfRange(data, 12, data.length)), StandardCharsets.UTF_8));
        long now = System.currentTimeMillis() / 1000;
        long issued = record.getLong("issued"), expires = record.getLong("expires");
        String url = PanelAddress.normalize(record.getString("url"));
        if (url == null || !url.startsWith("https://") || !url.equals(record.getString("url"))
                || issued > now + 120 || expires <= now || expires <= issued
                || expires - issued > 8 * 60 * 60 || expires > now + 8 * 60 * 60 + 120)
            throw new java.io.IOException("Invalid or expired address record");
        return url;
    }
    private static JSONObject sessionAt(JSONObject saved, String url, String cookie) throws Exception {
        JSONObject result = new JSONObject().put("url", url);
        try {
            if (cookie == null) throw new HttpFailure(401);
            request(url + "/api/state", null, cookie, null);
        } catch (HttpFailure expired) {
            if (expired.status != 401) throw expired;
            String credential = saved.getString("id") + "." + saved.getString("token");
            result.put("_cookie", request(url + "/api/device/session", new JSONObject(),
                    null, credential).getString("_cookie"));
        }
        return result;
    }
    static JSONObject connect(JSONObject saved, String cookie) throws Exception {
        String url = saved.getString("url");
        if (cookie != null) {
            try {
                request(url + "/api/state", null, cookie, null);
                return new JSONObject().put("url", url);
            } catch (Exception stale) {
                // Адреса змінилась або сесія закінчилась — нижче з'ясовуємо, що саме.
            }
        }
        // Адреса тунелю тимчасова. Постійний ключ телефона йде лише туди, де майнер
        // зараз: спершу питаємо автентичний запис, збережена адреса — коли його нема.
        String current = url;
        try { current = resolve(saved); }
        catch (Exception discoveryFailure) { /* relay недоступний: лишається збережена адреса */ }
        return sessionAt(saved, current, null);
    }
}
