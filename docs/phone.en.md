# Phone control (Android)

**Twitch Drop Farm Remote** shows on your phone what the miner on your computer is
doing and lets you control it: pause, switch channel, reload the inventory, farm
schedule, idle mode, log and claimed rewards.

The computer keeps farming. The phone is only a remote: it holds no Twitch or
Telegram tokens.

<img src="phone.en.jpg" alt="The panel on a phone" width="280">

You need miner `1.4` or later and Android 6 or later. On iPhone, use
[the browser](#without-the-app).

## 1. Enable access on the computer

1. Open **Settings**, the computer section, **Remote control**.
2. Enable the web panel and HTTPS access from the internet.
3. Apply. An address on `tunnl.gg` appears within a few seconds.

No router setup and no tunnl.gg account are needed.

## 2. Install the app

1. On the phone, open the
   [latest release](https://github.com/RiasJ1Dar/TwitchDropFarm/releases/latest) and
   download **`TwitchDropFarm-Remote-1.5.1.apk`**.
2. Open the file. Android asks for permission to install apps from this source;
   allow it for the browser you used.
3. Play Protect may warn that the app is unknown: it is not on Google Play. Take the
   APK only from this repository's releases page.

Install new versions over the old one: the pairing is kept.

## 3. Pair the phone

You need a one-time code. It is valid for **five minutes**. Get it either way:

- **on the computer**: Remote control → **Pair phone** → **Create code**;
- **in Telegram**, when you are away from the computer: send **`/pair`** to your bot.
  The web panel and HTTPS must already be enabled.

In the app, paste the **whole** code (it starts with `TDF1|`), name the phone and tap
**Pair and connect**. You will not need a code again: the phone stays trusted after
restarts. Up to ten phones can be paired.

## If it does not connect

- **PC unavailable**: check that the computer, the miner and HTTPS are on. While open,
  the app retries every 45 seconds.
- **The code is rejected**: five minutes have passed or a newer code was created. Get
  another one.
- **Access revoked on PC**: the phone was removed from the list. Pair it again.
- **HTTPS tunnel unavailable on the computer**: there is no internet or the network
  blocks SSH (port 22). The miner retries by itself.

**The address changes from time to time**: that is how the free tunnel works. The app
finds the new one by itself. In a browser, get a fresh address with `/tunnel`.

## Lost phone

On the computer: **Pair phone** → find it in the list → **Revoke**. Access ends at
once. Forgetting the connection in the app only clears the phone.

## Without the app

The same panel opens in any browser, including on iPhone: **`/tunnel`** in the bot
gives the address and the connection code.

## Security

- Only a phone paired with a one-time code has access.
- The key on the phone is stored encrypted and is not included in backups.
- The miner sends a new address through `ntfy.sh` encrypted: only your phone can read it.
- All traffic uses HTTPS. `tunnl.gg` is an intermediary: the tunnel goes through it. If
  you do not trust it, leave HTTPS access off; everything else works without it.
