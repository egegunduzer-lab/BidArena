# Sunum Konuşma Metni

Anlatım yaklaşık 6,5 dakika (demo hariç, demo yaklaşık 2 dakika). Metin ezberlemek için değil, iskelet olarak; iki-üç sesli provadan sonra kendi cümlelerinizle söyleyin. Aynı metin sunumun konuşmacı notlarında da var (sunum modunda yalnızca sizin ekranınızda görünür).

| Konuşmacı | Slaytlar | Yaklaşık süre |
|---|---|---|
| Hüseyin | 1, 2, 8, 13 | 1:40 |
| Yağız | 3, 4 (veri katmanı), 9, 10 (ilk yarı) | 1:40 |
| Ege | 4, 5, 6, 7, 10 (ikinci yarı), 11 (demo), 12 | 3:10 + demo |

---

## 1. Kapak · Hüseyin · 0:15

Merhaba, biz Grup 7. Projemiz BidArena: gerçek zamanlı bir açık artırma ve güvenli elden teslim platformu. Ben Hüseyin; Ege yazılım mimarımız ve süreç sorumlumuz, Yağız da veri, entegrasyon ve testten sorumlu.

## 2. Projenin amacı · Hüseyin · 0:35

BidArena'da satıcı ürününü kusurlarıyla birlikte süreli açık artırmaya çıkarıyor, alıcılar anlık teklif veriyor. Ödeme uygulamada alınmıyor: alıcı ürünü buluşmada inceliyor ve ödemeyi elden yapıyor. Sistem bu süreçte teklifleri, buluşmayı, iki taraflı teslim onayını ve satış olmazsa yedek alıcıyı yönetiyor. Dokümandaki dört senaryoyu sağda görüyorsunuz. Dokümanın temel başarı kriteri de şu: aynı anda gelen tekliflerde tutarlı sonuç üretmek. Mimari kararlarımızın çoğu bu kritere hizmet ediyor.

## 3. Prototipte çalışanlar · Yağız · 0:30

Prototipte çalışan modüller bunlar; her kartta dokümandaki modül harfi var. Canlı teklif motoru, kapanış, ilan kotası, güven puanı ve mobil alıcı uygulaması tamam. Randevu, teslim ve yedek alıcı akışları da sunucu tarafında testleriyle hazır; henüz arayüz ekranları yok, o yüzden "API" yazıyor. Son kart dokümanın istediği kritik iş kuralı testleri: toplamda 128 test.

*Geçiş:* Mimariyi Ege anlatacak.

## 4. Katmanlı mimari · Ege 0:40 + Yağız 0:15

**Ege:** Mimarimiz katmanlı. En üstte iki istemci var: web arayüzü ve telefona yüklenen PWA. Altında FastAPI ile REST ve WebSocket uç noktaları. Asıl önemli katman servis katmanı: bütün iş kuralları burada ve bu sınıflar HTTP'yi hiç bilmiyor. Bir kural ihlal edilirse kendi hatasını fırlatıyor, API katmanı bunu HTTP koduna çeviriyor. Böylece aynı servis REST'ten, WebSocket'ten ve testlerden aynı şekilde çağrılabiliyor. Teklif REST ile veriliyor; WebSocket sadece yayın için.

**Yağız:** En altta veri katmanı var. Şemayı tasarlarken kuralları sadece koda bırakmadık: mükerrer teklif için tekil index, tek aktif yedek davet için kısmi unique index ve çift onay olmadan teslimatı tamamlatmayan bir trigger veritabanında da var. Kodda bir hata olsa bile bu kurallar delinemiyor.

## 5. Eşzamanlı teklif: satır kilidi · Ege · 0:50

En kritik problem aynı anda gelen teklifler. Açık artırmanın son saniyesinde iki kişi aynı fiyatı görüp teklif verirse ikisi de kabul edilebilir. Bunu satır kilidiyle çözdük: teklif geldiğinde açık artırma satırını SELECT FOR UPDATE ile kilitliyoruz; aynı açık artırmaya gelen diğer teklifler sırada bekliyor. Kilitten sonra saati veritabanından alıyoruz, aynı isteğin tekrar gelip gelmediğine bakıyoruz, sonra kurallar, kayıt ve commit. Yayını commit'ten sonra yapıyoruz ki ekrana hiç gerçekleşmemiş bir teklif düşmesin. Optimistic locking'i de değerlendirdik, ama son saniyede çakışma olağan durum; isteklerin çoğu yeniden denemeye düşerdi. Kilit sadece o açık artırmanın satırında ve milisaniyeler sürüyor.

## 6. Kanıt · Ege · 0:30

Bunu testlerle kanıtladık. Testler gerçek PostgreSQL'de çalışıyor ve her teklif ayrı bir bağlantıyla aynı anda gönderiliyor. Aynı tutarda 100 teklif geldiğinde tam olarak biri kabul ediliyor. Aynı isteğin 30 kopyası tek kayıt oluşturuyor. Kotanın son hakkına gelen 10 istekten yalnızca biri geçiyor. En önemlisi son kutu: kilidi bilerek kaldırdık ve dört eşzamanlılık testinin dördü de düştü. Yani testler kilidi gerçekten doğruluyor.

## 7. Kapanış yarışı · Ege · 0:40

İkinci yarış durumu kapanışta. Son iki dakikada gelen teklif süreyi uzatıyor; ama kapanış görevi tam o anda çalışırsa, açık artırma kapandıktan sonra kabul edilmiş bir teklif oluşabilir. Kapanışı her saniye çalışan bir arka plan görevi yapıyor ve iki önlem alıyor. Satır bir teklif tarafından kilitliyse beklemeden atlıyor ve bir sonraki turda deniyor. Kilidi alınca da bitiş zamanını yeniden kontrol ediyor; süre uzadıysa kapatmıyor. On kapanış işlemini aynı anda çalıştırdığımızda tek kapanış ve tek randevu oluşuyor.

*Geçiş:* Tasarım desenlerini Hüseyin anlatacak.

## 8. Tasarım desenleri ve SOLID · Hüseyin · 0:45

Tasarım desenlerini gerçek bir ihtiyaç için kullandık. Observer: her açık artırma bir oda, ona bağlı WebSocket istemcileri gözlemci; teklif kabul edilince odadaki herkes haberdar oluyor. Strategy: güven puanında alıcı ve satıcı farklı kurallarla puanlanıyor; TrustScoreService tarafa göre doğru stratejiyi seçiyor ve sadece doğrulanmış olayları hesaba katıyor. Kural parametrelerini politika nesneleriyle dışarıdan veriyoruz, kural değişince kod değişmiyor. Kullanıcı bilgisi de tek bir bağımlılıktan okunuyor; giriş sistemi eklendiğinde sadece orası değişecek. Sınıf diyagramını ve teklif ile kapanışın sequence diyagramlarını koddaki metot adlarıyla birebir hazırladık.

## 9. Teslim ve yedek alıcı · Yağız · 0:35

Açık artırma bitince kazanan için bir randevu taslağı açılıyor. Önce iki taraf buluşma yerini ve saatini onaylıyor. Buluşmada alıcıya tek kullanımlık bir kod veriliyor, satıcı bunu girince eşleşme oluyor; kodun sadece özetini saklıyoruz, 15 dakika geçerli ve 5 deneme hakkı var. Sonra alıcı ve satıcı ayrı ayrı onaylıyor; tek taraflı onayla satış tamamlanmıyor. Alıcı gelmezse ya da ürün farklıysa otomatik ceza vermiyoruz, bir kayıt açılıyor. Satıcı da sıradaki teklif sahibine, onun kendi teklif tutarıyla 24 saatlik davet gönderebiliyor; aynı anda tek davet aktif oluyor.

## 10. Test, kalite ve süreç · Yağız 0:15 + Ege 0:15

**Yağız:** Testlerimizi SQLite değil gerçek PostgreSQL ile çalıştırıyoruz, çünkü satır kilidi, kısmi index ve trigger ancak orada test edilebilir. Randevu ve yedek alıcı akışları için 43 test yazdım; eşzamanlı teslim onayı ve eşzamanlı davet testleri de dahil.

**Ege:** Her push'ta GitHub Actions veritabanını kuruyor ve 128 testin hepsini çalıştırıyor. Görevleri issue'larla dağıttık, pull request'leri inceleyip birleştirdik, mimari kararları da dört ADR'de gerekçeleriyle yazdık.

## 11. Canlı demo · Ege · giriş 0:10 + demo ~2:00

Şimdi bunları canlı görelim: projeksiyonda bilgisayar, elimde telefona yüklü uygulama; ikisi aynı açık artırmada.

*(Demo akışı: [demo-senaryosu.md](demo-senaryosu.md))*

## 12. Kapsam kararları · Ege · 0:20

Son olarak bilinçli kapsam kararlarımız. Mobil uygulamayı Flutter yerine PWA olarak yaptık; backend istemciden bağımsız olduğu için Flutter sonradan backend değişmeden eklenebilir. Giriş sistemi ve paneller prototip dışında; gerekçesi ADR-04'te. Sonraki adımlarımız JWT ile giriş, randevu ve panel ekranları.

## 13. Teşekkürler · Hüseyin · 0:05

Dinlediğiniz için teşekkürler, sorularınızı alabiliriz.
