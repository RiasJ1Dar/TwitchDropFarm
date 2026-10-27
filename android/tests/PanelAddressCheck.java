import ua.twitchdropfarm.remote.PanelAddress;

/** Запускається звичайною JVM: без телефона перевіряє межі довіри адрес. */
public final class PanelAddressCheck {
    private static int passed;
    private static void check(boolean value) {
        if (!value) throw new AssertionError("Address check " + (passed + 1));
        passed++;
    }
    public static void main(String[] args) {
        check("https://abc.trycloudflare.com".equals(
                PanelAddress.normalize(" https://ABC.trycloudflare.com:443/ ")));
        for (String value : new String[] {
                "http://abc.trycloudflare.com", "https://evil.com",
                "https://abc.trycloudflare.com.evil.com", "https://abc.trycloudflare.com/path",
                "https://user@abc.trycloudflare.com", "https://abc.trycloudflare.com#token",
                "https://abc.trycloudflare.com?token=foo", "http://8.8.8.8:8765",
                "http://192.168.1.1:80", "http://172.32.1.1:8765", "http://192.168.001.1:8765",
                "file:///etc/passwd", "javascript:alert(1)", "http://127.0.0.1:65536",
                "http://10.0.0.256:8765", "https://abc.trycloudflare.com:8443"}) {
            check(PanelAddress.normalize(value) == null);
        }
        for (String value : new String[] {"http://127.0.0.1:8765", "http://10.1.1.1:1024",
                "http://172.16.1.2:65535", "http://192.168.1.2:8765"})
            check(value.equals(PanelAddress.normalize(value)));
        check(PanelAddress.sameOrigin("https://abc.trycloudflare.com",
                "https://abc.trycloudflare.com:443/api/state"));
        check(!PanelAddress.sameOrigin("https://abc.trycloudflare.com",
                "https://abc.trycloudflare.com.evil.com/"));
        check(!PanelAddress.sameOrigin("https://abc.trycloudflare.com", "javascript:alert(1)"));
        System.out.println("Android address checks: " + passed + "/0");
    }
}
