package ua.twitchdropfarm.remote;

/** Формат запрошення не містить токенів Twitch чи Telegram. */
public final class PairingCode {
    public final String url, code;
    private PairingCode(String url, String code) { this.url = url; this.code = code; }
    public static PairingCode parse(String value) {
        if (value == null || value.length() > 512) return null;
        String[] parts = value.trim().split("\\|", -1);
        if (parts.length != 3 || !parts[0].equals("TDF1")) return null;
        String url = PanelAddress.normalize(parts[1]);
        if (url == null || !url.startsWith("https://") || !url.equals(parts[1])
                || !parts[2].matches("[A-Za-z0-9_-]{43}")) return null;
        return new PairingCode(url, parts[2]);
    }
}
