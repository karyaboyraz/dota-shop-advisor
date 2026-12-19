# Dota Shop Advisor

[English](README.md)

Dota 2'nin co-op modu **Midway of Madness** için Windows overlay'i. Dükkan ekranını okur; hero'na, altınına ve elindeki
eşyalara göre o an yapılacak **tek** işi çerçeveyle gösterir: al, bitir, kilitle, yenile, can al ya da altın biriktir.

Yalnız öneri verir. Tıklamaz, tuşa basmaz, oyunun belleğini okumaz. Ekran görüntüsünü ve Valve'ın resmi
[Game State Integration](https://developer.valvesoftware.com/wiki/Counter-Strike:_Global_Offensive_Game_State_Integration)
verisini kullanır. Valve ile bağlantısı yoktur; kullanım riski sana aittir.

![Overlay, Assault Cuirass'ı bitirmeyi öneriyor](images/finish.jpg)

Öteki örnekler (kilitleme, can, yenileme, souvenir seçimi, augment takma) [İngilizce sayfada](README.md).

## Kurulum

1. [ZIP'i indir](https://github.com/karyaboyraz/dota-shop-advisor/releases/latest/download/dota-shop-advisor.zip) ve bir klasöre çıkar.
2. `INSTALL.bat`'a çift tıkla. Windows uyarırsa **Ek bilgi → Yine de çalıştır**. Python 3.12 yoksa kurar, üç Python paketini bu
   klasöre indirir, Windows'un İngilizce yazı okuma (OCR) paketi eksikse ekler (yönetici izni ister) ve Dota 2'nin `cfg`
   klasörüne bir Game State Integration dosyası kopyalar.
3. Steam → Dota 2 → Özellikler → Başlatma Seçenekleri: `-gamestateintegration`
4. Dota'nın görüntü modunu **Kenarlıksız Pencere** yap, Dota'yı yeniden aç.
5. `START.bat`'a çift tıkla. Pencere açılmaz; dükkan açılınca çerçeve görünür.

Güncelleme otomatiktir: `START.bat`, overlay açılmadan önce GitHub'da yeni sürüm var mı diye bakar ve varsa kurar (internet yoksa atlanır).
Bozulursa yeni ZIP'i klasörün üstüne çıkarıp `INSTALL.bat`'ı çalıştır. Eski `KUR.bat` ve `BASLAT.bat` silinebilir.

## Çerçeveler ve tuşlar

Çerçevenin üstünde ne yapılacağı yazar: `AL`, `BİTİR`, `BİRLEŞTİR`, `KİLİTLE`, `KİLİDİ AÇ`, `REROLL`, `CAN`, `SAT`,
`BİRİKTİR`, `SEÇ`, `TAMAM`.
Dükkanda yapılacak iş kalmayınca turkuaz `TAK` çerçevesi, bekleyen augment'in hangi eşyaya takılacağını gösterir.
Dükkan dışında harcanacak yetenek puanın varsa yeşil `ÖĞREN` çerçevesi yükseltilecek yeteneği gösterir (her hero'nun bu moddaki
en yaygın yetenek sırası). Hero seçim ekranında da henüz büyük finali geçmediğin, boştaki en güçlü hero işaretlenir.
Yazıların dili oyununkini izler: Dota Türkçeyse Türkçe, değilse İngilizce.

| Tuş | İş |
|---|---|
| F5 | Hedef eşyayı unut |
| F7 | Hero'lar arasında ilerle (oyun veri göndermezse); seçilen hero'nun adı görünür |
| F8 | Hedef eşyanın adını göster / gizle |
| F9 | Ekranı ve okunan metni `run` klasörüne kaydet (hata bildirmek için) |
| F10 | Kapat |

F5-F9 yalnız Dota öndeyken çalışır, F10 her pencerede.

## Bir eşyayı önerme

Takım arkadaşında o aura zaten var ya da o eşyayı istemiyorsun? Önerinin altında kırmızı `✕ ÖNERME: <eşya>` düğmesi var.
Sol tık: bu maçta bir daha önerilmez. Sağ tık: hiçbir zaman. Dükkanda farenin altındaki eşya için Delete da olur (Shift+Delete:
hiçbir zaman). Atlanan eşyalar düğmenin altında `↺` ile listelenir; tıklarsan yeniden önerilebilir. Liste `run\skip.json`'da durur.

## Nasıl karar veriyor

Normal çalışmada yapay zekâ yok. Windows OCR ekranı okur, kurallı bir planlayıcı sabit bir sırayla bakar: gerektiğinde can, eşya
bitir, parça al, kilitle, yenile, biriktir. Her eşyanın her hero ve perde için 0-100 arası puanı var.

Kurallar oyun dosyalarından ve herkese açık 2.463 maçtan geliyor (2.049'u, yaklaşık 8.200 oyuncu koşusu, 4-7. zorlukta). Sınama
sonuçları ve puanların kaynağı [İngilizce sayfada](README.md#how-it-decides).

Dota yamalanınca yeni fiyat, tarif ve havuz dosyalarını herkese açık
[GameTracking-Dota2](https://github.com/SteamDatabase/GameTracking-Dota2) deposundan indirir, dener, bozuksa eskisiyle devam
eder. Yalnız dosya indirir. Kayıt: `run\update.log`.

## Kullanıcı sayısı

`INSTALL.bat`, bilgisayarının kullanıcı olarak sayılıp sayılamayacağını sorar. Yalnız "y" dersen günde bir kez üç şey
gönderilir: bilgisayarında üretilen rastgele bir numara (her gün aynısı), sürüm ve yazı dili. Ad, Steam kimliği, maç ya da donanım bilgisi
gönderilmez; sunucu IP adresini yalnız istek sınırı için kullanır, saklamaz. Hayır desen de her şey aynı çalışır. Sonradan değiştirmek için klasörde
`.venv\Scripts\python.exe usage.py no` (ya da `yes`).

## Sınırlar

- Türkçe ve İngilizce Dota'yı destekler. Türkçe Dota'da 2560x1440'ta oynandı. İngilizce Dota yalnız yedi maç videosunun
  kareleriyle sınandı.
- 16:9 ekran gerekir. 1920x1080, 1.396 kayıtlı ekran küçültülerek sınandı: %97,6'sında öneri aynı çıktı. Gerçek 1080p
  ekranda henüz denenmedi.
- Canlı olarak 5. zorlukta yedi hero ile oynandı: Dawnbreaker, Muerta, Legion Commander, Axe, Dark Seer, Hoodwink,
  Windranger. Dördü daha maç videolarının kareleriyle denetlendi. Öteki 20 hero yalnız tekrarlardan
  alınan dükkanlarda denendi.
- Son denetimde, geliştirirken kullanılmamış 124 dükkan vardı (31 hero'nun her biri için 4). Programın cevabını görmeyen iki yapay
  zekâ hakeminin ikisi de öneriyi 110'unda kabul etti, 8'inde ikisi de etmedi. Bu, önerinin ne sıklıkta makul olduğunu gösterir;
  kazanma oranı değildir.
- Öneri her zaman doğru değildir, kazanmayı garanti etmez.
- Çerçeve hiç çıkmıyorsa başlatma seçeneğini, kenarlıksız pencereyi ve `run\crash.log` dosyasını denetle. F9 ile kaydedilen
  dosyalarda Steam kimliğin yoktur ama ekrandaki oyuncu adları görünebilir; paylaşmadan önce bak.

Veri kaynakları ve isteğe bağlı yapay zekâ denetimi için [İngilizce sayfaya](README.md) bak.
