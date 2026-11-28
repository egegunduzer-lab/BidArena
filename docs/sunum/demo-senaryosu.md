# Sunum ve Demo Senaryosu (2 Aralık 2026)

Toplam süre 7–8 dakika. Slaytlar 13 adet; her slaytın konuşmacı notunda önerilen konuşmacı ve anlatılacak noktalar var.

## Konuşmacı dağılımı ve süre

| # | Slayt | Konuşmacı | Süre |
|---|---|---|---|
| 1 | Kapak | Hüseyin | 0:15 |
| 2 | Projenin amacı ve dört senaryo | Hüseyin | 0:30 |
| 3 | Prototipte çalışan modüller | Yağız | 0:30 |
| 4 | Katmanlı mimari | Ege; veri katmanını Yağız tamamlar (şema, kısıtlar, trigger) | 0:40 + 0:10 |
| 5 | Eşzamanlı teklif: satır kilidi (ADR-02) | Ege | 0:50 |
| 6 | Kanıt: eşzamanlılık testleri | Ege | 0:30 |
| 7 | Kapanış ile son dakika teklifinin yarışı (ADR-03) | Ege | 0:40 |
| 8 | Tasarım desenleri ve SOLID | Hüseyin | 0:45 |
| 9 | Senaryo 2 ve 3: teslim ve yedek alıcı | Yağız | 0:35 |
| 10 | Test, kalite ve süreç | Yağız (test yaklaşımı, Senaryo 2–3 testleri) + Ege (CI, kuralı kaldırma kontrolleri) | 0:30 |
| 11 | Canlı demo | Ege yönetir; Hüseyin adımları teklif sequence diyagramına bağlar; Yağız reddedilen kuralları anlatır | 2:00 |
| 12 | Kapsam kararları ve sonraki adımlar (ADR-04, PWA) | Ege | 0:20 |

Dağılım ilkesi: herkes kendi yazdığı kodu ve dokümanı anlatır (git geçmişiyle uyumlu). Hüseyin: Strategy, sınıf ve sequence diyagramları. Yağız: şema/modeller, randevu ve yedek alıcı. Ege: teklif motoru, kapanış, kota, CI, ADR'ler, arayüz ve PWA.

**Hazırlık notu:** Slayt 8'deki Observer satırı (`ConnectionManager`) Ege'nin kodu; Hüseyin sunumdan önce Ege ile üzerinden geçsin. State deseni sorulursa: randevu ve davet durumları ayrı State sınıflarıyla değil, izin verilen geçişleri tanımlayan kurallar ve satır kilidiyle yönetiliyor.
| 13 | Teşekkürler / sorular | Hep birlikte | – |

## Demo hazırlığı (sunumdan 10 dakika önce)

Telefon ve bilgisayar aynı ağda olmalı. Okul Wi-Fi'si cihazlar arası bağlantıyı engelleyebileceği için telefonun kişisel erişim noktasını kullanmak en güvenlisi.

1. Demo verisini sıfırla (açık artırma 1, 4 dakika sonra bitecek):
   ```
   cd backend
   venv\Scripts\python demo_reset.py --ends-in 240
   ```
2. Backend: `venv\Scripts\python -m uvicorn main:app --port 8000`
3. Bilgisayar ekranı: `frontend_web` klasöründe `npm run dev` → `http://localhost:5173/?auction=1&user=5` (Mehmet)
4. Telefon: ikinci terminalde `frontend_web` klasöründe `npm run mobile` → çıktıdaki `Network:` adresi + `/?auction=1&user=6` (Elif). Kurulu PWA kullanılacaksa yeni IP adresini telefonda `chrome://flags` → "Insecure origins treated as secure" ayarına ekleyip uygulamayı yeniden kur.
5. Kontrol: iki ekranda da sağ üstte **"Canlı"** yazıyor, fiyat 11.500 ₺.

## Demo akışı (yaklaşık 2 dakika)

| Zaman | Ne yapılır | Gösterilen kural |
|---|---|---|
| 0:00 | Telefondan Elif minimum teklifi verir | Projeksiyondaki ekran yenilenmeden güncellenir (WebSocket, commit sonrası yayın) |
| 0:20 | Bilgisayardan Mehmet teklif verir; Can'in otomatik limiti karşılık verirse gösterilir | Otomatik teklif; telefonda "Teklifiniz geçildi" bildirimi ve titreşim |
| 0:45 | Telefonda düşük bir tutar girilir | "Teklif en az … TL olmalı": kural sunucuda uygulanır |
| 1:05 | Geri sayım 2 dakikanın altındayken teklif verilir | "Süre 2 dakika uzatıldı" (anti-sniping), iki ekranda da |
| 1:30 | Süre uzadığı için kapanış 2 dakikadan sonra gelir | Soru-cevap sırasında ekranda açık bırakılır; süre dolunca kazanan ve "buluşma randevusu taslağı açıldı" görünür |

Senaryo 2 ve 3 (randevu, tek kullanımlık kod, yedek alıcı) sorulursa `http://localhost:8000/docs` sayfasından gösterilebilir.

## B planı

- **Telefon bağlanamazsa:** Aynı akış bilgisayarda iki tarayıcı sekmesiyle yapılır (`user=5` ve `user=6`).
- **Sunucu ya da veritabanı çalışmazsa:** Önceden alınmış ekran görüntüleri gösterilir (canlı teklif, "teklifiniz geçildi", süre uzatma, kapanış). Ekran görüntülerini sunumdan önce kendi ekranınızdan alın.
- **Süre kısalırsa:** Demo 1:05'teki adımla bitirilir, kapanış sözlü anlatılır.

## Olası sorular ve kısa cevaplar

| Soru | Cevap |
|---|---|
| Neden optimistic locking değil? | Son saniyede çakışma olağan; sürüm kontrolüyle isteklerin çoğu yeniden denemeye düşer. Kilit her teklifi bir kez, sırayla işler (ADR-02). |
| Kilit performansı düşürmez mi? | Kilit yalnızca ilgili açık artırmanın satırında ve milisaniyeler sürüyor; farklı açık artırmalar birbirini beklemiyor; tek satır kilitlendiği için deadlock yok. |
| Saat neden veritabanından? | İstemci saati güvenilmez; `now()` işlem başını verir, kilitte beklenen süreyi saymaz. `clock_timestamp()` kilitten sonra okunur. |
| Mükerrer teklif nasıl engelleniyor? | Idempotency-Key; kontrol kilitten sonra yapılır; veritabanında `(bidder_id, idempotency_key)` tekil index'i son savunma hattı. |
| Birden fazla sunucuda ne olur? | Kapanış SKIP LOCKED ve yeniden kontrolle güvenli; WebSocket yayını süreç içi olduğu için Redis Pub/Sub gerekir (ADR-01). |
| Strategy deseni neden? | Alıcı ve satıcı güven puanı ayrı kurala bağlı; yeni bir rol için servis değişmeden yeni strateji eklenir. |
| Testlerin işe yaradığını nereden biliyorsunuz? | Kuralı bilerek kaldırıp testlerin düştüğünü gördük: kilit (4/4 test), kapanış kontrolü, kota kilidi, veritabanı kuralları. |
| Mobil uygulama nerede? | PWA olarak telefona yükleniyor; Flutter yerine bu yolun gerekçesi ADR-04'te. Backend istemciden bağımsız. |
