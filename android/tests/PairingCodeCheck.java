import ua.twitchdropfarm.remote.PairingCode;

public final class PairingCodeCheck {
    private static int passed;
    private static void check(boolean ok) {
        if (!ok) throw new AssertionError("Pairing code check " + (passed + 1));
        passed++;
    }
    public static void main(String[] args) {
        String secret = "abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG";
        String valid = "TDF1|https://phone.tunnl.gg|" + secret;
        PairingCode parsed = PairingCode.parse(" " + valid + " ");
        check(parsed != null && parsed.code.equals(secret)
                && parsed.url.equals("https://phone.tunnl.gg"));
        for (String value : new String[] {null, "", valid + "|extra", valid.replace("TDF1", "TDF2"),
                valid.replace("https:", "http:"), valid.replace("phone.tunnl.gg", "evil.example"),
                valid.replace("phone.tunnl.gg", "phone.tunnl.gg.evil.example"),
                valid.replace("phone.tunnl.gg", "user@phone.tunnl.gg"),
                valid.replace("phone.tunnl.gg", "phone.tunnl.gg/path"),
                valid.replace(secret, "short"), valid.replace(secret, secret + "A"),
                valid.replace(secret, secret.substring(1) + "\n"),
                "TDF1|http://192.168.1.2:8765|" + secret})
            check(PairingCode.parse(value) == null);
        System.out.println("Android pairing checks: " + passed + "/0");
    }
}
