# AnketBulut: Kubernetes üzerinde çok kiracılı SaaS platformu

**Ders:** Bulut Bilişim, Proje 8 &nbsp;|&nbsp; **Öğrenci No:** 231118060

AnketBulut, her müşteriye ayrı bir ortamda anket uygulaması sunar. Müşteri kayıt formunu doldurur; platform Kubernetes kümesinde ona özel bir namespace, kaynak kotası, ağ kuralları, veritabanı şeması ve alt alan adı açar. Müşteri ayrıldığında bunların hepsi silinir.

| Beklenen çıktı | Durum | Kanıt |
|---|---|---|
| Kayıt ekranından birkaç dakikada yeni ortam | Azure'da 11,0, yerel kümede 5,9 saniye (ortanca) | [Bölüm 6.1](#61-ortam-açma-ve-kapama-süresi), [8.1](#81-test-ve-ölçümler) |
| Kiracıların birbirinin verisine erişemediği test | Yerelde ve Azure'da 17 kontrolün 17'si geçti | [Bölüm 5](#5-izolasyon-testi), [8.1](#81-test-ve-ölçümler) |
| Müşteri başına kaynak ve maliyet raporu | Yönetim panelinde | [Bölüm 7](#7-kaynak-kullanımı-ve-maliyet) |

> **Ölçüm ortamı:** 5 ve 6. bölümlerdeki sonuçlar yerel k3s kümesinde (Kubernetes 1.33, Docker içinde tek düğüm) alınmıştır. Azure sonuçları [Bölüm 8](#8-azure-sonuçları)'dedir.

## 1. Amaç

Çok kiracılı bir serviste iki uç seçenek vardır. Herkesin aynı uygulamayı ve tabloyu paylaşması ucuzdur, ama unutulan tek bir `WHERE musteri_id = ...` koşulu bütün müşterilerin verisini açığa çıkarabilir. Her müşteriye ayrı küme ve veritabanı sunucusu vermek ise güvenlidir, ama pahalıdır.

Bu proje ortada bir yol kurar: küme ve veritabanı sunucusu ortaktır, uygulama podları ve veri alanı müşteriye özeldir. Ayrımı uygulama kodu değil, Kubernetes ve PostgreSQL sağlar.

## 2. Mimari

![Mimari diyagram](docs/mimari.svg)

Sistem iki uygulamadan oluşur:

- **Platform (`platform/`)**: Kayıt ekranını ve yönetim panelini sunar, kiracı ortamlarını açar ve siler. Kubernetes API'sine erişebilen tek parçadır.
- **Anket (`anket/`)**: Müşterinin kullandığı uygulamadır. Aynı imaj her kiracıda ayrı çalışır. Hangi müşteriye hizmet verdiğini bilmez; yalnızca kendisine verilen veritabanı hesabıyla bağlanır.

### 2.1 Kullanılan bulut servisleri

| Servis | Görevi | Neden bu seçim? |
|---|---|---|
| Azure Kubernetes Service (Free) | Bütün podları çalıştırır | Kontrol katmanı ücretsizdir, yalnızca düğüm ödenir |
| Cilium (AKS veri düzlemi) | NetworkPolicy kurallarını uygular | Politika motoru olmayan kümede kurallar sessizce etkisiz kalır |
| Azure Database for PostgreSQL | Müşteri kaydı ve kiracı şemaları | Yedekleme ve güncelleme Azure'dadır; özel ağdadır, internetten erişilemez |
| Azure Container Registry | İmajlar | Düğümler parola yerine yönetilen kimlikle imaj çeker |
| Azure DNS | `*.alan-adı` kaydı | Tek yıldız kayıt sayesinde yeni müşteri için DNS yayılımı beklenmez |
| Azure Monitor / Log Analytics | Konteyner logları ve metrikleri | AKS eklentisidir; günlük 0,5 GB sınırı maliyeti korur |
| Bütçe uyarısı | %50 ve %90'da e-posta | Unutulan kaynağın faturasını önler |

Alan adı yoksa `<müşteri>.9-205-253-143.nip.io` biçiminde adresler kullanılır. nip.io, adresin içindeki IP'ye çözülen ücretsiz bir DNS servisidir.

### 2.2 Yeni müşteri kaydolunca ne olur?

1. `POST /api/tenants` adresi doğrular ve kaydı `provisioning` durumuyla veritabanına yazar. Yönetim anahtarı üretilir; yalnızca SHA-256 özeti saklanır.
2. Arka planda müşteriye özel PostgreSQL kullanıcısı ve şeması açılır.
3. Namespace, kota, ağ kuralları, Secret, Service, Ingress ve en son Deployment uygulanır. Güvenlik kuralları podlardan önce gelir; pod hiçbir an korumasız çalışmaz.
4. Podların hazır olması beklenir, ardından müşterinin adresi ingress üzerinden denenir. Azure'da adresin geçerli bir Let's Encrypt sertifikası sunması da şarttır; sertifika alınamazsa en çok dört kez istenir.
5. Durum `ready` olur ve kayıt ekranı adresi gösterir.

Bir adım başarısız olursa açılan kaynaklar geri alınır ve kayıt `failed` olur; yarım kalan ortam para harcamaz.

![Kayıt ekranı](docs/img/azure-kayit.png)

## 3. İzolasyon katmanları

| Katman | Önlem | Engellediği durum |
|---|---|---|
| Veri | Kiracı başına ayrı PostgreSQL rolü ve şeması | Uygulamada SQL açığı olsa bile başka şema okunamaz |
| Ağ | Varsayılan kapalı NetworkPolicy; yalnızca ingress, DNS ve veritabanı açık | Kiracıdan kiracıya, Kubernetes API'ye ve internete bağlantı |
| Kaynak | ResourceQuota ve pod limitleri | Bir müşterinin kümeyi tüketmesi |
| Çalışma ortamı | Pod Security `restricted`, root olmayan kullanıcı, salt okunur disk | Konteynerden düğüme sızma |
| Kimlik | Kiracı podlarında Kubernetes token'ı yok | Ele geçen podun küme API'sini kullanması |
| Yetki | Platform hesabı Secret oluşturabilir, `get` ve `list` yetkisi yoktur | Platformun mevcut Secret'ları topluca okuması |
| Girdi | Adreste yalnızca `a-z`, `0-9`, `-` | SQL ve YAML enjeksiyonu |

Paketler kota olarak uygulanır. Kotada bir fazla pod payı vardır; yoksa kesintisiz güncelleme sırasında yeni pod açılamazdı.

| Paket | Kopya | Pod başına CPU (istek / sınır) | Pod başına bellek (istek / sınır) | En çok pod |
|---|---:|---:|---:|---:|
| Başlangıç | 1 | 50m / 250m | 96 / 192 MiB | 2 |
| Profesyonel | 2 | 100m / 500m | 128 / 256 MiB | 3 |

## 4. Kurulum

### 4.1 Yerel deneme (ücretsiz)

Docker ve Python 3 yeterlidir. Windows'ta Git Bash kullanılır.

```bash
bash scripts/yerel.sh                 # kümeyi ve platformu kurar
python scripts/izolasyon_testi.py     # 17 kontrol
python scripts/olcum.py               # süre ve gecikme ölçümü
bash scripts/yerel.sh sil             # kümeyi siler
```

Platform `http://localhost:8088`, yönetim paneli `http://localhost:8088/panel` adresindedir.

### 4.2 Azure

Azure Cloud Shell'de çalıştırılır; gereken araçlar orada kuruludur.

```bash
git clone <depo adresi> anketbulut && cd anketbulut
cp infra/terraform.tfvars.example infra/terraform.tfvars   # e-posta ve bütçe tarihi doldurulur
bash scripts/azure.sh kur
PLATFORM_URL=https://$(terraform -chdir=infra output -raw base_domain) KUBECTL=kubectl python3 scripts/izolasyon_testi.py
bash scripts/azure.sh sil                                  # bütün kaynakları siler
```

Terraform durum dosyası veritabanı parolasını içerir; `.gitignore` ile depodan uzak tutulur. Depoda hiçbir parola yoktur.

Rapor PDF'i README'den üretilir: `pip install markdown && python scripts/rapor_pdf.py`

### 4.3 Dizin yapısı

```text
platform/   kontrol düzlemi: kayıt, kurulum akışı, maliyet hesabı, panel
anket/      her kiracıda çalışan anket uygulaması
k8s/        platformun ve yerel PostgreSQL'in Kubernetes dosyaları
infra/      Azure altyapısı (Terraform)
scripts/    kurulum, izolasyon testi ve ölçüm betikleri
```

### 4.4 Otomatik testler

Her gönderimde GitHub Actions birim testlerini (44 test) ve Terraform doğrulamasını çalıştırır; ayrıca gerçek bir k3s kümesi kurup izolasyon testini tekrarlar. İmajlar ancak üçü de geçerse yayınlanır.

## 5. İzolasyon testi

`scripts/izolasyon_testi.py` iki geçici müşteri açar. A müşterisi, kendi podundan ve kendi kimlik bilgileriyle B'nin verisine ulaşmaya çalışır. Engelleme testlerinin yanında izin verilen yolun çalıştığı da kontrol edilir; böylece bozuk bir ortam yanlışlıkla başarılı görünmez.

| # | Test | Sonuç | Ayrıntı |
|---|---|---|---|
| 1 | B kendi anketini oluşturur ve görür | Geçti | HTTP 201 |
| 2 | A'nın uygulamasında B'nin anketi görünmez | Geçti | 0 kayıt |
| 3 | A'nın anahtarı B'de geçersiz | Geçti | HTTP 401 |
| 4 | A, B'nin ortamını silemez | Geçti | HTTP 401 |
| 5 | A'nın DB kullanıcısı kendi tablosunu okur | Geçti | okundu |
| 6 | A'nın DB kullanıcısı B'nin tablosunu okuyamaz | Geçti | InsufficientPrivilege |
| 7 | A müşteri kayıt defterini okuyamaz | Geçti | InsufficientPrivilege |
| 8 | A, B'nin DB rolüne geçemez | Geçti | InsufficientPrivilege |
| 9 | B'nin podu portu dinliyor (kontrol) | Geçti | açık |
| 10 | A'nın podundan B'nin poduna ağ erişimi yok | Geçti | bağlantı reddedildi |
| 11 | A'nın podundan Kubernetes API'ye erişim yok | Geçti | bağlantı reddedildi |
| 12 | A'nın podundan internete çıkış yok | Geçti | bağlantı reddedildi |
| 13 | Kota, 6 kopya isteğini durdurur | Geçti | 2 pod |
| 14 | Ayrıcalıklı pod reddedilir | Geçti | PodSecurity |
| 15 | Platform Secret oluşturur ama okuyamaz | Geçti | create=yes, get=no |
| 16 | Silinen müşterilerin namespace'i kalmadı | Geçti | 0 artık |
| 17 | Silinen müşterilerin DB rolü ve şeması kalmadı | Geçti | 0 artık |

**Testin yerelde bulduğu hata:** İlk çalıştırmada 1 ve 3 numaralı testler HTTP 503 ile kaldı. Podlar hazırdı, ama ingress yönlendirmesi henüz oturmamıştı; yani platform müşteriye erken "hazır" diyordu. Çözüm olarak platform, durumu değiştirmeden önce müşterinin adresinden art arda üç başarılı yanıt bekler (`Kube.wait_reachable`). Azure'daki çalıştırmanın bulduğu hatalar [Bölüm 8.2](#82-yalnızca-bulutta-ortaya-çıkan-hatalar)'dedir.

## 6. Ölçümler

Ham veri: [`docs/olcum.json`](docs/olcum.json)

### 6.1 Ortam açma ve kapama süresi

| İşlem | 1 | 2 | 3 | 4 | 5 | Ortanca |
|---|---:|---:|---:|---:|---:|---:|
| Açma (sn) | 5,9 | 5,9 | 5,7 | 5,9 | 5,9 | **5,9** |
| Kapama (sn) | 11,1 | 11,1 | 11,1 | 11,2 | 11,2 | **11,1** |

İmajlar düğümde hazırdı. Yeni bir düğümde ilk kurulum, imaj indirme süresi kadar uzar.

### 6.2 Gürültülü komşu

Bir müşteriye 20 eşzamanlı istemciyle saniyede yaklaşık 158 istek gönderilirken, başka bir müşterinin yanıt süresi ölçüldü.

| Sakin müşteri | İstek | Hata | Ortanca | 95. yüzdelik |
|---|---:|---:|---:|---:|
| Komşu boştayken | 350 | 0 | 5,5 ms | 26,0 ms |
| Komşu yük altındayken | 328 | 0 | 5,3 ms | 27,4 ms |

Fark ölçüm gürültüsü düzeyindedir: her müşterinin CPU sınırı ayrı olduğu için bu yük komşuya yansımadı. Test tek düğümde ve 10'ar saniyelik pencerelerle yapıldı; veritabanını zorlayan bir yükü temsil etmez.

### 6.3 Platform çökerse

İki müşteri kurulurken platform podu zorla silindi. Yeni pod, veritabanında `provisioning` durumunda kalan kayıtları bulup işi baştan yürüttü ve iki ortam da 7,7 saniye içinde hazır oldu. Bunu, bütün adımların tekrar çalıştırılabilir (idempotent) olması sağlar. Çalışan müşteriler platforma bağlı değildir; platform sıfır kopyaya indirildiğinde müşteri adresleri HTTP 200 vermeyi sürdürdü. Bu sırada yalnızca yeni kayıt ve silme yapılamaz.

## 7. Kaynak kullanımı ve maliyet

![Azure'daki yönetim paneli](docs/img/azure-panel.png)

Platform her dakika (yerel kümede 15 saniyede bir) metrics-server'dan CPU ve bellek kullanımını okur, son 24 saatin ortalamasını gösterir. Aylık maliyet iki parçadan oluşur:

- **Doğrudan pay:** Ayrılan ve kullanılan kaynağın büyük olanı, düğüm ücretine oranlanır. Kaynak ayıran müşteri kullanmasa da o kapasite başkasına verilemez.
- **Ortak pay:** Boş kapasite, veritabanı, IP ve kayıt deposu müşteri sayısına bölünür.

Payların toplamı her zaman toplam faturaya eşittir; bu, birim testiyle kontrol edilir.

| Kalem (liste fiyatı) | Birim fiyat | Aylık (730 saat) |
|---|---:|---:|
| AKS düğümü, 1 × Standard_B2s_v2 | 0,096 USD/saat | 70,08 USD |
| PostgreSQL B1ms | 0,0199 USD/saat | 14,53 USD |
| Container Registry Basic | 0,1666 USD/gün | 5,07 USD |
| Statik IPv4 | 0,005 USD/saat | 3,65 USD |
| **Toplam** | | **93,32 USD** |

Fiyatlar 24.12.2026'da Azure Retail Prices API'den alınmıştır. Kurulumun yapıldığı Denmark East bölgesi için API'de düğüm fiyatı bulunmadığından düğümde West Europe fiyatı kullanılmıştır; diğer kalemler Denmark East fiyatıdır. Veritabanı diski, yük dengeleyici kuralları, ağ trafiği ve log toplama hesaba dahil değildir; gerçek fatura bir miktar yüksek çıkar. Bu kurulumun üç günlük karşılığı yaklaşık 9 USD'dir.

Üç müşteride Başlangıç paketinin maliyeti 30,00 USD, Profesyonel paketinki 33,32 USD çıkar. Bunun 28,72 USD'si ortak paydır. **Sonuç:** Az müşteriyle maliyeti belirleyen paket değil, sabit giderdir. On Başlangıç müşterisinde kişi başı maliyet 9,33 USD'ye düşer.

## 8. Azure sonuçları

Sistem 24.12.2026'da Azure for Students aboneliğiyle Denmark East bölgesine kuruldu: tek düğümlü AKS (Kubernetes 1.36, Standard_B2s_v2), PostgreSQL 16 (B1ms), ACR ve Log Analytics. Terraform 19 kaynağı yaklaşık 7 dakikada açtı. Canlı adres (kaynaklar silinene kadar): <https://9-205-253-143.nip.io>

### 8.1 Test ve ölçümler

Bölüm 5'teki izolasyon testi Azure'da tekrarlandı ve **17 kontrolün 17'si geçti**.

| İşlem | 1 | 2 | 3 | 4 | 5 | Ortanca |
|---|---:|---:|---:|---:|---:|---:|
| Açma (sn) | 14,7 | 11,0 | 9,7 | 17,3 | 10,6 | **11,0** |
| Kapama (sn) | 12,6 | 11,7 | 11,6 | 20,0 | 12,3 | **12,3** |

Açma süresine, müşterinin HTTPS sertifikasının alınması da dahildir; yerel kümede bu adım yoktur.

Gürültülü komşu testinde komşuya saniyede yaklaşık 49 istek gönderildi. Süreler Türkiye'deki bir bilgisayardan ölçüldü; ağ gecikmesi ve her istekte yeniden kurulan TLS bağlantısı dahildir.

| Sakin müşteri | İstek | Hata | Ortanca | 95. yüzdelik |
|---|---:|---:|---:|---:|
| Komşu boştayken | 30 | 0 | 312,7 ms | 851,2 ms |
| Komşu yük altındayken | 23 | 0 | 343,4 ms | 1354,1 ms |

Ortanca 313 ms'den 343 ms'ye, 95. yüzdelik 851 ms'den 1354 ms'ye çıktı; hata olmadı. Pencere başına yalnızca 23-30 istek ölçülebildiği ve süreye internet gecikmesi karıştığı için bu fark kesin bir sonuç sayılmaz. Yine de ingress ve veritabanı ortak olduğundan yükün bir kısmının komşuya yansıması beklenir; kota yalnızca müşterinin kendi podlarını sınırlar.

Ham veri: [`docs/olcum-azure.json`](docs/olcum-azure.json)

### 8.2 Yalnızca bulutta ortaya çıkan hatalar

1. **Sertifikasız "hazır":** Platform, sertifika gelmeden yaklaşık 10 saniye önce ortamı hazır gösteriyordu; müşteri tarayıcıda güvenlik uyarısı görürdü. Artık adres geçerli sertifikayla yanıt verene kadar beklenir.
2. **Yabancı sunucuya giden adres:** `kafe-5` adlı müşterinin adresi `kafe-5.9.205.253.143.nip.io` oluyordu. nip.io buradaki ilk IP'yi, yani `5.9.205.253`'ü buluyor ve trafik başkasının sunucusuna gidiyordu. IP artık tireli yazılır (`9-205-253-143`) ve `kafe-1-2-3-4` gibi IP'ye benzeyen adlar reddedilir.

Konsol görüntüleri ve harcama özeti [Ek](#ek-azure-konsolu-ve-harcama)'tedir.

## 9. Sınırlar ve geliştirme fikirleri

- Veritabanı sunucusu ortaktır. Durursa bütün müşteriler etkilenir. Üretimde yüksek erişilebilirlik seçeneği açılmalıdır.
- PostgreSQL'in sistem katalogları herkese açıktır; bir kiracı diğerlerinin **verisini** okuyamaz, ama rol ve şema **adlarını** görebilir. Bu da gizlenmek istenirse kiracı başına ayrı veritabanı gerekir.
- Platform tek kopya çalışır. Birden çok kopya için kalıcı bir iş kuyruğu gerekir.
- Kiracının veritabanı disk kullanımı ölçülür, ama sınırlandırılmaz.
- Oy verme herkese açıktır; aynı kişinin tekrar oy vermesi engellenmez.
- Azure'daki adrese internetten açılan yeni bağlantıların yaklaşık %1-2'si ilk denemede yanıt almadı. Aynı anda küme içinden yapılan 871 istekte kayıp yoktu ve kümede düşen paket görülmedi. Kaybın yolda mı yoksa yük dengeleyicide mi olduğu belirlenemedi.
- Kayıt ekranı da herkese açıktır. Maliyeti sınırlamak için toplam müşteri sayısı 10 ile kısıtlıdır.

## 10. Yapay zekâ kullanım beyanı

Bu projede Anthropic Claude (Claude Code) kullanılmıştır. Uygulama kodu, Kubernetes ve Terraform dosyaları, test ve ölçüm betikleri, mimari diyagram ve bu raporun metni yapay zekâ ile hazırlanmıştır. Rapordaki test ve ölçüm sonuçları betiklerin gerçekten çalıştırılmasıyla elde edilmiştir.

## Ek: Azure konsolu ve harcama

Kaynak grubu:

![Azure kaynak grubu](docs/img/azure-kaynak-grubu.png)

AKS iş yükleri; her müşteri kendi ad alanındadır:

![AKS iş yükleri](docs/img/azure-aks.png)

PostgreSQL sunucusu:

![PostgreSQL sunucusu](docs/img/azure-postgresql.png)

### Harcama

Bütçe uyarısı aylık 30 USD'ye kurulmuştur; %50 ve %90'da e-posta gönderir.

![Bütçe](docs/img/azure-butce.png)

Harcama özeti, Bölüm 7'deki liste fiyatlarından hesaplanmıştır:

| Kalem | Saatlik | Günlük | 3 günlük |
|---|---:|---:|---:|
| AKS düğümü | 0,0960 USD | 2,30 USD | 6,91 USD |
| PostgreSQL B1ms | 0,0199 USD | 0,48 USD | 1,43 USD |
| Container Registry Basic | 0,0069 USD | 0,17 USD | 0,50 USD |
| Statik IPv4 | 0,0050 USD | 0,12 USD | 0,36 USD |
| **Toplam** | **0,1278 USD** | **3,07 USD** | **9,20 USD** |

Tutar, Azure for Students aboneliğinin 100 USD'lik kredisinden karşılanır; aboneliğe kart tanımlı değildir. Teslimden sonra bütün kaynaklar `scripts/azure.sh sil` ile kaldırılır.
