[Українська](README.md) · [English](README.en.md) · [Español](README.es.md) · [Português](README.pt.md) · [Deutsch](README.de.md) · [Français](README.fr.md) · [Polski](README.pl.md) · **Türkçe** · [简体中文](README.zh.md)

# TwitchDropFarm

![Mimari](docs/architecture.en.png)

Etkileşimli şema: [tarayıcıda aç](https://riasj1dar.github.io/TwitchDropFarm/architecture.en.html) (GitHub sayfa değil, HTML kaynağını gösterir).


Twitch'te **timed drop** toplama — açık bir tarayıcı olmadan, ekranda yayın
açmadan. Program envanteri kendi okur, neyi toplamaya değeceğine karar verir,
uygun bir kanal bulur ve Twitch'e izlenme süresi iletir; alınan ödülleri de
penceresinde, sistem tepsisinde ve Telegram'da gösterir.

Platform başına bir ikili (Windows `.exe`, Linux, macOS); yanında çalışma ortamı yok:
ne Node.js, ne Playwright, ne paketlenmiş tarayıcı. Giriş Edge, Chrome veya Chromium ile.
Otomatik güncelleme yalnızca Windows `.exe` için.

![Program penceresi](docs/window.en.png)

*1.4 sürümünün penceresi. Veriler örnektir.*

## Neler yapar

- **Yetişemeyeceğini önceden söyler**: kalan süre, hâlâ gereken izleme
  dakikalarından azsa bunu vaktinde bildirir.
- **Kendi seçer.** Dört kip: öncelik listesine göre, en yakın bitiş tarihine
  göre, en sıkı uyuma göre (mümkün olduğunca çok kampanyayı bitirmek için) veya
  yalnızca hesabın bağlı olduğu ve gerçek bir eşya verilen kampanyalar.
- **394 kanala kadar izler** — PubSub üzerinden — ve yayın kapandığında geçiş
  yapar.
- **Dropları otomatik alır** ve hemen bir sonrakine geçer.
- **Dört sekmeli bir pencere**: Madencilik, Kanallar, Envanter, Ayarlar.
  1.4 ile yenilendi: neyin toplandığı, ne kadar kaldığı ve saat kaçta hazır olacağı
  bir bakışta görünür. Kanal arama, envanter filtresi ve her biri koyu ve açık on iki
  renk takımı var.
- **Sistem tepsisi**: küçültme, bildirimler, arka planda başlatma.
- **Telegram botu**: durum, envanter, kampanyalar, duraklat/devam et, kanal
  değiştirme, öncelik yönetimi, tam yeniden başlatma — düğmelerle veya komutlarla.
- **Android uygulaması** (1.4'ten itibaren): durum, duraklatma, kanallar ve zaman
  çizelgesi telefondan, yönlendirici ayarı olmadan. [Kurulum ve eşleştirme (İngilizce)](docs/phone.en.md).
- **İki bilgisayar, tek hesap** (1.4'ten itibaren): kopyalar aynı Telegram botu üzerinden
  anlaşır ve yalnızca biri farmlar. Ana bilgisayarı ayarlardan işaretleyebilirsiniz;
  diğeri yalnızca ana bilgisayar çevrimdışıyken çalışır.
- **Zaman çizelgesi ve boşta modu** (1.4'ten itibaren): farm saatleri ve drop yokken
  izlenecek kanallar.
- **Aksaklıkları atlatır**: ağ kopması, DNS'in kaybolması, bilgisayarın uykuya
  geçmesi, Twitch'in geçici hataları. En kötü durumda kendini yeniden başlatır.
- **Takılmayı fark eder**: dakikalar birikmeyi bırakırsa (örneğin aynı hesapla
  başka bir yerde elle Twitch izleniyorsa) susmak yerine bunu söyler.
- **Arayüz dilleri** (Ayarlar): varsayılan Ukraynaca; ayrıca English, Español,
  Português, Deutsch, Français, Polski, Türkçe, 简体中文. Rusça yok. Günlük
  Ukraynaca kalır. Telegram botu penceredeki dilin aynısını kullanır.

## Gereksinimler

- Windows 10/11 — tam destek (pencere, tepsi, `.exe`, otomatik başlatma, otomatik güncelleme)
- Linux / macOS — ikili veya kaynaktan GUI+tepsi; elle otomatik başlatma ([docs/autostart-linux-macos.md](docs/autostart-linux-macos.md)); otomatik güncelleme yok
- Python 3.10+ — kaynak veya ikili derleme
- Edge, Chrome veya Chromium — yalnızca ilk giriş için

## İndirme (v1.5.2)

Sürüm: [v1.5.2](https://github.com/RiasJ1Dar/TwitchDropFarm/releases/tag/v1.5.2).

| Platform | Dosya |
|---|---|
| Windows — yükleyici | [TwitchDropFarm-Setup-1.5.2.exe](https://github.com/RiasJ1Dar/TwitchDropFarm/releases/download/v1.5.2/TwitchDropFarm-Setup-1.5.2.exe) |
| Windows | [TwitchDropFarm.exe](https://github.com/RiasJ1Dar/TwitchDropFarm/releases/download/v1.5.2/TwitchDropFarm.exe) (otomatik güncelleme) |
| Linux x86_64 | [TwitchDropFarm-linux-x86_64](https://github.com/RiasJ1Dar/TwitchDropFarm/releases/download/v1.5.2/TwitchDropFarm-linux-x86_64) |
| macOS | [TwitchDropFarm-macos](https://github.com/RiasJ1Dar/TwitchDropFarm/releases/download/v1.5.2/TwitchDropFarm-macos) |
| Android | [TwitchDropFarm-Remote-1.5.2.apk](https://github.com/RiasJ1Dar/TwitchDropFarm/releases/download/v1.5.2/TwitchDropFarm-Remote-1.5.2.apk) |

`manifest.json` yalnızca Windows otomatik güncellemesi içindir. Linux/macOS’ta otomatik güncelleme yok. Elle otomatik başlatma: [docs/autostart-linux-macos.md](docs/autostart-linux-macos.md).

## Çalıştırma

Kaynaktan:

```bash
python -m venv env
env\Scripts\pip install -r requirements.txt
env\Scripts\python main.py
```

Derlenmiş `.exe`:

```bash
dist\TwitchDropFarm.exe
```

İlk açılışta program, Twitch giriş sayfasını bir tarayıcı penceresinde açar. Orada
her zamanki gibi giriş yap, pencere kendiliğinden kapanır. Giriş
yapıldıktan sonra belirteç saklanır ve bir daha sorulmaz.

### Argümanlar

| Argüman | Ne yapar |
|---|---|
| `--console` | pencere yok, yalnızca konsol — sunucu veya otomatik başlatma için |
| `--tray` | tepsiye küçültülmüş olarak başla |
| `--log` | ayarlarda kapalı olsa bile günlük tut |
| `-v`, `-vv`, `-vvv` | günlüklerde daha çok ayrıntı (tekrarlanabilir) |
| `--auth-only` | yalnızca kimlik doğrula ve çık |
| `--dump-inventory` | tüm kampanyaları ve dropları yaz, sonra çık |
| `--test-telegram` | deneme iletisi gönder ve çık |
| `--export` | geçmişi ve envanteri CSV ve HTML olarak durum klasörüne kaydet, sonra çık |
| `--probe-protocol` | Twitch'in programın sorgularını hâlâ kabul edip etmediğini denetle, sonra çık |
| `--version` | sürüm |

## Ayarlar

`settings.json`, durum dizininde bulunur (aşağıya bakın) ve ilk açılışta kendi
oluşur. Örnek: [`settings.example.json`](settings.example.json).

| Anahtar | Anlamı |
|---|---|
| `farm_mode` | `0` — öncelik listesi, `1` — en yakın bitiş, `2` — en sıkı uyum, `3` — yalnızca bağlı kampanyalar |
| `language` | varsayılan `uk`; ayrıca `en`, `es`, `pt`, `de`, `fr`, `pl`, `tr`, `zh`; `auto` — Windows dili. Bot pencereyi izler |
| `priority` | oyunlar, tercih sırasına göre |
| `exclude` | dokunulmayacak oyunlar |
| `farm_cosmetics` | yalnızca rozet ve emote veren kampanyaları kabul et |
| `items_first` | önce oyun eşyaları, eşya yokken rozetler (1.4'ten itibaren, varsayılan olarak açık) |
| `verify_channel_drops` | her kanalın droplarını Twitch'e ayrıca sor. Varsayılan olarak kapalı: denetim bazen yanılır ve uygun kanalları eler |
| `primary_pc` | ana bilgisayar bu: çevrimiçiyken diğerindeki kopya bekler (1.4'ten itibaren, aynı Telegram botu gerekir) |
| `start_in_tray` | küçültülmüş başlat |
| `tray_notifications` | açılır bildirimler |
| `dark_theme` | koyu pencere teması |
| `theme_preset` | renk takımı: boş “Twitch” demektir, ya da `ocean`, `arctic`, `teal`, `forest`, `gold`, `ember`, `cherry`, `rose`, `grape`, `mono`, `midnight` (on iki takım, 1.4'ten itibaren) |
| `progress_style` | `rainbow` — gökkuşağı ilerleme çubuğu, `state` — renk farm durumunu gösterir |
| `festive` | yılbaşı süslemesi: 20 Aralık – 10 Ocak arası ışıklar ve kar (1.5'ten itibaren, varsayılan olarak açık) |
| `drop_images` | ödül görsellerini indir ve listede göster (~6 MB önbellek) |
| `image_size` | listedeki görsel boyutu, 16–96 |
| `inventory_view` | `list` — yoğun liste, `tiles` — her kampanya için ödülleriyle bir kart |
| `watch_games` | izlenen oyunlar: yeni kampanya çıktığında bildirim |
| `autostart` | Windows ile başlat (kayıt defterinden silinirse kayıt geri eklenir) |
| `check_updates` | GitHub'da daha yeni sürüm olup olmadığını denetle: açılışta ve ardından günde iki kez |
| `skip_hopeless` | bitişe kadar hiçbir dropun yetişmeyeceği kampanyaları atla |
| `keep_log` | günlük tut (varsayılan olarak açık) |
| `log_dir` | günlük klasörü; boş — `Belgeler\TwitchDropFarm` |
| `hint_links` | hesap bağlantısı gereken kampanyalar için ipucu ver (`priority` ve `watch_games` oyunları için) |
| `discord_webhook` | önemli olaylar (ödüller, takılma, kopan bağlantı, hatalar) için Discord webhook adresi; boş — kapalı |
| `browser_path` | otomatik bulma başarısız olursa tarayıcı yolu |
| `proxy` | istekler için vekil sunucu |

Neredeyse her şey pencerede, “Ayarlar” sekmesinde değiştirilir. Yalnızca dosyada:
`proxy`, `browser_path`, `verify_channel_drops`, `tray_notifications`
ve Telegram ayrıntıları. Dosyadaki değişiklikler yeniden başlatmadan sonra geçerli olur.

### Telegram

1. [@BotFather](https://t.me/BotFather) üzerinden bir bot oluşturun ve belirteci
   alın.
2. Botunuza herhangi bir şey yazın ki `chat_id` değerinizi görsün.
3. `settings.json` içinde:

```json
"telegram": {
    "enabled": true,
    "bot_token": "BELIRTECINIZ",
    "chat_ids": [CHAT_ID_DEGERINIZ],
    "allow_control": true,
    "notify_critical": true,
    "notify_rewards": true,
    "notify_routine": false,
    "report_every_hours": 6
}
```

4. Doğrulayın: `main.py --test-telegram`

`chat_ids` bir beyaz listedir. Başka yerden geleni yok sayar; yani botu bulan bir
yabancı miner'ı yönetemez.

Komutlar: `/status`, `/inventory`, `/campaigns`, `/pause`, `/resume`,
`/switch <kanal>`, `/priority add|remove <oyun>`, `/reload`, `/hide`, `/show`, `/reboot`,
`/watch add|remove <oyun>`, `/report [gün]`, `/export`, `/update`, `/menu`, `/help`.
`/report` son 90 günü özetler (1–365 arası), `/update` bulunan güncellemeyi kurar.
Komutların çoğu `/menu` içinde düğme olarak da vardır.

## Durum nerede tutulur

`%LOCALAPPDATA%\TwitchDropFarm\`

```
auth.json        Twitch belirteci
cookies.jar      çerezler
settings.json    ayarlar
log.txt          günlük: burada değil, Belgeler/TwitchDropFarm içinde
history.jsonl    drop geçmişi (/report ve dışa aktarma için)
seen-campaigns.json  daha önce görülen kampanyalar (watch_games için)
theme.json       pencereden kaydedilen tema
images           ödül resimleri önbelleği
lock.file        aynı bilgisayarda iki kopyaya karşı koruma
browser_profile  giriş için kullanılan tarayıcı profili
```

Günlük `Belgeler\TwitchDropFarm\log.txt` dosyasına (ya da `log_dir` klasörüne) yazılır; Belgeler
klasörü yoksa durum klasörüne. Dışa aktarma (`--export`, `/export`) durum klasörüne `history.csv`,
`history.html`, `inventory.csv` ve `inventory.html` yazar.

Durum dizini programın yanında değil, kullanıcı başına birdir — aksi hâlde her
yeni kopya yeniden giriş isterdi. Tersini istiyorsanız (USB bellek, başkasının
bilgisayarı) `.exe` yanına boş bir `portable.txt` dosyası koyun: durum orada
yaşar.

## Derleme

```bash
env\Scripts\python.exe -m PyInstaller build.spec --noconfirm
```

Kolayca yanılabileceğiniz üç nokta:

- Derlemeden önce **çalışan `.exe`'yi durdurun**, yoksa `PermissionError`.
- **Derlemeyi yarıda kesmeyin.** Yarıda kalan PyInstaller, `DLL load failed while
  importing _tkinter` ile ölen kırpılmış bir `.exe` bırakır. Kod hatası gibi
  görünür ama değildir.
- Gereksiz yere **`--clean` eklemeyin** — daha yavaş, faydasız.

## Denetimler

```bash
main.py --dump-inventory     canlı Twitch'ten tüm kampanyalar
main.py --test-telegram      bot
tests\core_check.py          çekirdek mantığı (ağsız)
tests\bot_check.py           bot testleri (ağsız)
tests\live_check.py          çekirdek, canlı Twitch'e karşı
```

## Nasıl kurgulanmış

```
core/protocol   Twitch'in özel API'si hakkındaki olgular — bizim kararlarımız değil
core/config     yollar, aralıklar, sınırlar
core/toolbox    bağımsız araçlar
core/api        ağ, yeniden denemeler, dayanıklılık
core/identity   belirteç ve başlıklar
core/model      kampanyalar ve droplar
core/channels   kanallar ve izlenme iletimi
core/pubsub     abonelikler
core/miner      yalnızca karar mantığı
auth/           tarayıcı penceresinde Twitch girişi
gui/            pencere ve tepsi
notify/         Telegram
```

Ayrım bilinçlidir: `protocol`, Twitch'in dayattığını anlatır (GraphQL persisted
query özetleri, HLS izleme biçimi, konu adları); `config` ise bizim
kararlarımızı tutar. İkisini karıştırmak, hangisini değiştirebileceğinizi
bilmemek demektir.

Tarayıcı denetimi, `aiohttp` üzerine yazılmış kendi Chrome DevTools Protocol
istemcimizdir. Playwright ve Selenium bilerek kullanılmaz: ikisi de kendi çalışma
ortamlarını sürükler, oysa projenin şartı tek ve kendine yeten bir `.exe`.

## Sınırlar

- Yalnızca Windows. Mimaride taşımayı engelleyen bir şey yok, ama tarayıcı
  yolları, tepsi ve otomatik başlatma Windows için yazılmıştır.
- Twitch, özel API'sinin olduğu gibi kalacağına söz vermez. Persisted query
  özetleri değişirse onarılması gereken `core/protocol.py`'dir.
- Süreç başına tek hesap.

## Uyarı

Program, tarayıcıda açık bir yayının yapacağını yapar — sadece ekranın önünde bir
insan olmadan. İzlemeyi otomatikleştirmek Twitch'in Hizmet Şartları'yla
çelişebilir. Risk kullanıcıya aittir; yazar, hesabınıza gelebilecek sonuçlardan
sorumluluk kabul etmez.

## Lisans

MIT — bkz. [LICENSE](LICENSE).
