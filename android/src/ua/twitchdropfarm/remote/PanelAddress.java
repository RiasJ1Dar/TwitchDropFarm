package ua.twitchdropfarm.remote;

import java.net.URI;
import java.util.Locale;

/** Адреси панелі: HTTPS tunnl.gg або явна IPv4 у локальній мережі. */
public final class PanelAddress {
    private PanelAddress() {}
    public static String normalize(String text) {
        try {
            URI uri = new URI(text.trim());
            String host = uri.getHost();
            if (host == null || uri.getUserInfo() != null || uri.getQuery() != null
                    || uri.getFragment() != null || !(uri.getPath().isEmpty() || uri.getPath().equals("/")))
                return null;
            host = host.toLowerCase(Locale.ROOT);
            int port = uri.getPort();
            if ("https".equalsIgnoreCase(uri.getScheme())
                    && host.matches("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\\.tunnl\\.gg")
                    && (port == -1 || port == 443))
                return "https://" + host;
            if ("http".equalsIgnoreCase(uri.getScheme()) && localIPv4(host)
                    && port >= 1024 && port <= 65535)
                return "http://" + host + ":" + port;
        } catch (Exception invalid) {
            return null;
        }
        return null;
    }
    private static boolean localIPv4(String host) {
        if (!host.matches("[0-9]+\\.[0-9]+\\.[0-9]+\\.[0-9]+")) return false;
        String[] parts = host.split("\\.");
        int[] ip = new int[4];
        for (int i = 0; i < 4; i++) {
            if (parts[i].length() > 3 || (parts[i].length() > 1 && parts[i].startsWith("0"))) return false;
            ip[i] = Integer.parseInt(parts[i]);
            if (ip[i] > 255) return false;
        }
        return ip[0] == 10 || ip[0] == 127 || (ip[0] == 192 && ip[1] == 168)
                || (ip[0] == 172 && ip[1] >= 16 && ip[1] <= 31);
    }
    public static boolean sameOrigin(String base, String target) {
        try {
            URI left = new URI(base);
            URI right = new URI(target);
            return left.getScheme().equalsIgnoreCase(right.getScheme())
                    && left.getHost().equalsIgnoreCase(right.getHost())
                    && (left.getPort() == right.getPort()
                        || (left.getScheme().equals("https")
                            && (left.getPort() == -1 || left.getPort() == 443)
                            && (right.getPort() == -1 || right.getPort() == 443)));
        } catch (Exception invalid) {
            return false;
        }
    }
}
