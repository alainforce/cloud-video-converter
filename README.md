# Bulut Tabanlı Video Dönüştürme Servisi

**Ders:** Bulut Bilişim, Samsun Üniversitesi · **Proje:** 30 · **Öğrenci:** Alain Force Rado Kpoghomou

Kullanıcı bir video yükler. Sistem bu videoyu bir kuyruk üzerinden işçilere dağıtır ve
farklı çözünürlüklere (örneğin 480p ve 720p) dönüştürür. Sistem AWS üzerinde çalışır.

**Ana sonuç:** AWS Fargate'te 20 videoluk bir grup 1 işçiyle 987.0 saniyede, aynı işlemci
modeline sahip 6 işçiyle 210.2 saniyede bitti. Yani 6 işçi 4.69 kat daha hızlıydı.

## 1. Amaç

Video dönüştürmek yavaş bir iştir. Yaklaşık 30 saniyelik bir klip, bir işlemci çekirdeğini
yaklaşık bir dakika meşgul edebilir. Web sunucusu bu işi kendisi yapsaydı kullanıcı beklerdi.
Aynı anda birkaç video gelince de sunucu tıkanırdı.

Bu projede iki iş birbirinden ayrıldı:

- **API** videoyu alır ve hemen cevap verir. Dönüştürme yapmaz.
- **İşçiler** (*worker*) videoyu daha sonra, ayrı konteynerlerde dönüştürür. İş çoğalınca
  işçi sayısı artırılabilir.

Projenin ana sorusu şudur: **İşçi sayısı artınca toplam süre ne kadar kısalır? Süre neden
işçi sayısıyla aynı oranda kısalmaz?** Cevabı [Sonuçlar](#5-sonuçlar) bölümündedir.

## 2. Mimari

```mermaid
flowchart LR
    user([Kullanıcı])
    subgraph aws [AWS]
        subgraph fargate [ECS Fargate]
            api[API<br/>FastAPI]
            workers[İşçiler<br/>Python + FFmpeg<br/>1-8 konteyner]
        end
        s3[(S3<br/>input/ ve output/)]
        sqs[[SQS kuyruğu<br/>video-jobs]]
        dlq[[Hatalı iş kuyruğu<br/>video-jobs-dlq]]
        ecr[ECR<br/>Docker imajları]
    end
    user -- "1. yükle" --> api
    api -- "2. videoyu kaydet" --> s3
    api -- "3. iş ekle" --> sqs
    sqs -- "4. iş al" --> workers
    workers <-- "5. videoyu oku,<br/>sonucu kaydet" --> s3
    sqs -. "3 başarısız denemeden sonra" .-> dlq
    ecr -. "imajlar" .-> fargate
```

*Şekil 1. Sistemin mimarisi. Oklardaki numaralar aşağıdaki adımlardır.*

1. Kullanıcı videoyu API'ye yükler ve hemen bir iş numarası (`job_id`) alır.
2. API videoyu S3'te `input/<job_id>/` altına kaydeder.
3. API kuyruğa küçük bir mesaj koyar. Mesajda videonun yeri ve istenen çözünürlükler yazar.
4. Boşta olan bir işçi mesajı alır. API ve işçiler birbirleriyle doğrudan konuşmaz.
5. İşçi videoyu indirir, FFmpeg ile dönüştürür ve sonuçları `output/<job_id>/` altına
   kaydeder. En son `done.json` dosyasını yazar ve ancak ondan sonra mesajı siler.

Kullanıcı işin durumunu `GET /videos/{job_id}` ile sorar. API, S3'teki dosyalara bakar ve şu
cevaplardan birini verir: `queued` (sırada), `processing` (işleniyor), `done` (bitti) veya
`failed` (başarısız).

### Bir şey bozulursa ne olur?

- **İşçi çökerse:** SQS, bir işçinin aldığı mesajı silmez, 5 dakika gizler (*visibility
  timeout*). İşçi çökerse mesajı silemez. Süre dolunca mesaj yeniden görünür ve işi başka bir
  işçi alır. Böylece iş kaybolmaz.
- **Dönüştürme 5 dakikadan uzun sürerse:** İşçi gizleme süresini her dakika yeniler
  (*heartbeat*). Bu yüzden ikinci bir işçi aynı işe başlamaz.
- **Aynı iş yine de iki kez çalışırsa:** Dosya adları yalnızca işe bağlıdır. İkinci çalışma,
  aynı dosyaların üzerine yazar ve fazladan kopya oluşmaz (*idempotent* iş).
- **Video bozuksa:** İş 3 kez denenir. Son denemede işçi hatanın nedenini `failed.json`
  dosyasına yazar. SQS mesajı hatalı iş kuyruğuna taşır ve diğer işler beklemez.

Bu durumlar laptopta denendi:

| Deneme (laptop) | Sonuç |
|---|---|
| Heartbeat kapalı, gizleme süresi 10 s, iş 25–30 s | Aynı iş iki kez çalıştı |
| Heartbeat açık, aynı ayarlar | İş bir kez çalıştı |
| Çalışan işçi zorla kapatıldı (`docker kill`), gizleme süresi 10 s | Başka bir işçi işi 34 s sonra bitirdi |
| Çalışan işçi normal şekilde durduruldu | İşi geri verdi, diğer işçi 0.1 s'den kısa sürede aldı |
| Bozuk video | 3 denemeden sonra hatalı iş kuyruğuna gitti |

## 3. Kullanılan bulut servisleri

| Servis | Bu projedeki görevi | Neden seçildi? |
|---|---|---|
| **S3** | Orijinal ve dönüştürülmüş videoları saklar | Büyük dosyalara uygundur ve bütün işçiler ona erişebilir |
| **SQS** | Bekleyen işleri tutar | Yönetilecek bir sunucu yoktur, tekrar deneme kuralları hazır gelir |
| **ECS Fargate** | API'yi ve işçileri çalıştırır | Her konteyner kendi işlemci payını alır, sunucu yönetmek gerekmez |
| **ECR** | Docker imajlarını saklar | Fargate imajları buradan indirir |
| **IAM** | Her konteynere kendi izinlerini verir | Kodda ve konteynerlerde AWS anahtarı gerekmez |
| **CloudWatch Logs** | Konteynerlerin kayıtlarını tutar | Konteyner kapanır ama kayıtlar kalır |
| **CloudFormation** | Yukarıdaki kaynakları oluşturur ve siler | Her şey tek dosyadadır: [`infra/template.yml`](infra/template.yml) |

**Neden tek bir EC2 sunucusu değil?** Tek ve küçük bir sunucuda bütün işçiler aynı işlemciyi
paylaşır. O zaman işçi eklemek işi hızlandırmaz. Laptoptaki sınırsız ölçüm bu etkiyi gösterir
([Bölüm 5.2](#52-laptop-sonuçları)).

![AWS CloudFormation ekranı](docs/cloudformation.png)

*Şekil 2. CloudFormation'ın oluşturduğu 25 kaynağın ilk kısmı. Hesap numarası kapatılmıştır.*

![AWS ECS ekranı](docs/ecs-running.png)

*Şekil 3. ECS Fargate'te çalışan iki konteyner: bir API ve bir işçi (25 Aralık 2026).*

![AWS S3 ekranı](docs/s3.png)

*Şekil 4. Biten bir işin S3'teki dosyaları: 480p ve 720p videolar, `started.json` ve `done.json`.*

### Güvenlik

- S3 alanı gizlidir, herkese açık erişim tamamen kapalıdır.
- Her konteyner yalnızca kendi işine yetecek izinlere sahiptir. Örneğin API kuyruğa iş
  ekleyebilir ama iş silemez. İşçi `input/` klasörünü okuyabilir ama oraya yazamaz.
- İşçilere dışarıdan bağlanılamaz. API yalnızca tek bir IP adresinden açılır.
- Kodda ve Git geçmişinde AWS anahtarı yoktur.

## 4. Kurulum

### 4.1 Laptopta çalıştırma

Geliştirme sırasında [Floci](https://github.com/floci-io/floci) kullanılır. Floci, AWS'yi
bilgisayarda taklit eden bir programdır. Bu yüzden AWS hesabı gerekmez.

**Gerekenler:** Git, Python 3.12, Docker Desktop ve FFmpeg. Komutlar Windows PowerShell içindir.

```powershell
# 1. Python kütüphanelerini kur
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. Ayar dosyasını oluştur; Floci'yi, API'yi ve bir işçiyi başlat
Copy-Item .env.example .env
docker compose up -d --build --wait

# 3. Depolama alanını ve kuyrukları oluştur
python scripts/setup_local_aws.py

# 4. Deneme videosu oluştur (samples klasörüne kaydedilir)
python scripts/make_test_video.py
```

Sonra http://localhost:8000/docs adresini açın ve videoyu `POST /videos` ile yükleyin. İşin
durumunu `GET /videos/{job_id}` ile izleyin: `queued` → `processing` → `done`.

```powershell
docker compose logs -f worker              # işçilerin kayıtlarını izle
docker compose up -d --scale worker=4      # 4 işçi çalıştır
docker compose down                        # her şeyi durdur (-v eklenirse veriler de silinir)
```

### 4.2 AWS'ye kurma

Bütün komutlar sırasıyla [infra/README.md](infra/README.md) dosyasındadır. Adımlar şunlardır:

1. CloudFormation ile bütün kaynakları tek komutla oluştur. Bu adımda 0 konteyner çalışır.
2. API ve işçi imajlarını hazırla ve ECR'ye yükle.
3. Kullanırken konteyner sayısını artır, iş bitince yeniden 0 yap.
4. Proje bitince S3 alanını boşalt ve bütün kaynakları tek komutla sil.

## 5. Sonuçlar

Aynı video grubu hem laptopta hem AWS Fargate'te, farklı işçi sayılarıyla dönüştürüldü.

- **Video grubu:** 22–36 saniyelik 20 klip (toplam 10 dakika, 1080p), 480p'ye dönüştürüldü
- **Yöntem:** Önce işçiler hazır olur, sonra bütün işler aynı anda kuyruğa konur
- **Toplam süre:** İlk işin başlangıcından son işin bitişine kadar geçen süre
- **Hızlanma:** 1 işçinin süresi ÷ N işçinin süresi. Her tur kendi 1 işçilik ölçümüyle karşılaştırılır

Ondalık sayılar, grafikler ve sonuç dosyalarıyla aynı olsun diye nokta ile yazılmıştır.

### 5.1 AWS Fargate sonuçları (ana ölçüm)

Ölçümler 14 Aralık 2026'da iki tur olarak yapıldı. Her işçi 1 vCPU ve 2 GB bellek kullandı.
Ölçüm sırasında API kapalıydı, işleri laptop kuyruğa gönderdi. 200 işin hepsi ilk denemede
başarılı oldu.

**Fargate, 1. tur** (adil karşılaştırma 1, 2, 4 ve 6 işçidir)

| İşçi sayısı | Toplam süre | Hızlanma | İşçilerin CPU modeli |
|---:|---:|---:|---|
| 1 | 987.0 s | 1.00× | Aynı |
| 2 | 516.9 s | 1.91× | Aynı |
| 4 | 266.8 s | 3.70× | Aynı |
| 6 | 210.2 s | 4.69× | Aynı |
| 8 | 142.1 s | 6.94× | Karışık (1 işçi çok daha hızlı) |

**Fargate, 2. tur** (farklı CPU modelleri karıştı)

| İşçi sayısı | Toplam süre | Hızlanma | İşçilerin CPU modeli |
|---:|---:|---:|---|
| 1 | 971.2 s | 1.00× | Tek işçi |
| 2 | 299.8 s | 3.24× | Karışık (1 işçi çok daha hızlı) |
| 4 | 196.2 s | 4.95× | Karışık (1 işçi çok daha hızlı) |
| 6 | 155.8 s | 6.23× | Karışık (1 işçi çok daha hızlı) |
| 8 | 128.6 s | 7.55× | Karışık (1 işçi çok daha hızlı) |

![Laptop ve Fargate karşılaştırması](experiments/results/laptop-vs-fargate.png)

*Şekil 5. Solda toplam süre (dakika), sağda hızlanma. Mavi: laptop, işçi başına 1 CPU. Turuncu:
Fargate 1. tur. Yeşil: Fargate 2. tur. Kesikli çizgi: ideal hızlanma. İçi boş noktalar:
işçilerin CPU modelleri farklıydı.*

**İki tur neden bu kadar farklı?** Konteynerin hangi makinede çalışacağını AWS seçer. "1 vCPU"
her zaman aynı işlemci demek değildir. İşçiler, işlemci modellerini de kaydeder. Çoğu işçide
Intel Xeon 8259CL vardı. "Karışık" yazan ölçümlerde ise bir işçi daha yeni olan Xeon 6975P-C
ile çalıştı. Bu işlemci aynı klipleri 2.3 kat daha hızlı dönüştürdü.

Bu işçi daha çok iş de aldı. 2. turda 2 işçi varken 20 işin 14'ünü o yaptı. 2 işçinin 3.24 kat
hızlı görünmesinin nedeni budur. Bu yüzden iki turun ortalaması burada kullanılmadı.
**Ölçeklenmeyi en doğru gösteren sonuç, 1. turdaki 1, 2, 4 ve 6 işçidir.**

**Fargate'te işçiler birbirini yavaşlatmadı.** Xeon 8259CL kullanan işçilerde bir iş ortalama
yaklaşık 50 saniye sürdü. Bu süre 1 işçiyle de 8 işçiyle de neredeyse aynıydı.

**O zaman 6 işçi neden 6 kat hızlı değil?** Çünkü işler sonda eşit bitmez. 20 iş, 6 işçiye eşit
bölünemez ve kliplerin uzunlukları farklıdır. Sona doğru bazı işçilere iş kalmaz. 1. turda 6
işçi, zamanın yalnızca %80'inde çalıştı. Hesap sonucu açıklıyor:

> 6 işçi × 0.80 (çalışma oranı) × 49.3 / 50.5 (ortalama iş süresi) ≈ 4.7

Eşit işlemcili bir simülasyon da ([`simulate.py`](experiments/simulate.py), 20 bin rastgele iş
sırası) bu grup için ortalama 1.95×, 3.7×, 5.2× ve 6.6× hızlanma verdi (2, 4, 6 ve 8 işçi).
Bunlar ölçüm değil, hesaplanmış değerlerdir. Yani bu kadar küçük bir
grupta eşit işçilerle bile ideal hıza ulaşılamaz.

**S3 ve SQS yavaşlatmadı.** Fargate'te hiçbir indirme 0.25 saniyeden, hiçbir yükleme 0.15
saniyeden uzun sürmedi.

### 5.2 Laptop sonuçları

Aynı deney önce laptopta yapıldı. Bilgisayarda Intel Core i7-12700H vardı (14 çekirdek, 20 iş
parçacığı). İki farklı ayar denendi: işçilere CPU sınırı koymadan ve her işçiye 1 CPU vererek.

| İşçi sayısı | Laptop, sınırsız: süre | Hızlanma | Laptop, işçi başına 1 CPU: süre | Hızlanma |
|---:|---:|---:|---:|---:|
| 1 | 113.9 s | 1.00× | 1090.1 s | 1.00× |
| 2 | 96.4 s | 1.18× | 627.0 s | 1.74× |
| 4 | 91.9 s | 1.24× | 366.9 s | 2.97× |
| 6 | ölçülmedi | | 273.4 s | 3.99× |
| 8 | 87.4 s | 1.30× | 209.1 s | 5.21× |

![Laptop sonuçları](experiments/results/local-comparison.png)

*Şekil 6. Yalnızca laptop. Mavi: CPU sınırı yok. Turuncu: işçi başına 1 CPU.*

**CPU sınırı yokken işçi eklemek neredeyse işe yaramadı.** Tek bir FFmpeg zaten işlemcinin
çoğunu kullanıyor. 8 işçi olunca aynı işlemciyi paylaşıyorlar ve ortalama iş süresi 5.7
saniyeden 30.9 saniyeye çıkıyor.

**Her işçiye 1 CPU verilince 8 işçi 5.21 kat hızlı oldu.** 8 kat olmamasının iki nedeni var:

1. **İşler sonda eşit bitmiyor.** 8 işçi, zamanın %80'inde çalıştı.
2. **İşler yavaşlıyor.** Ortalama iş süresi 54.5 saniyeden 67.0 saniyeye çıktı, çünkü bütün
   işçiler aynı fiziksel işlemciyi ve belleği paylaşıyor.

> 8 işçi × 0.80 (çalışma oranı) × 54.5 / 67.0 (yavaşlayan işler) ≈ 5.2

**Laptop ile Fargate arasındaki en önemli fark budur:** İşçi sayısı artınca laptopta her iş
yavaşladı, Fargate'te ise aynı CPU modelinde yavaşlamadı.

## 6. Maliyet

**AWS'de toplam yaklaşık $0.29 kredi kullanıldı** (25 Aralık 2026, tahmini). Bu tutar, yeni
hesaplara verilen $100 krediden karşılandı.

![AWS kredi ekranı](docs/credit.png)

*Şekil 7. AWS kredi özeti. Tahmini kullanım $0.29, kalan kredi $99.71. Kesin tutar ("Total
amount used") aylık fatura kapanınca güncellenir, bu yüzden henüz $0.00 görünür.*

| Tutar | Neyi gösterir? |
|---|---|
| **$0.29** | AWS'nin tahmini: hesaptaki bütün kullanım |
| **$0.21** | Bizim tahminimiz: yalnızca Fargate ölçümünde çalışan işçiler |

Bizim tahminimiz, konteynerlerin çalışma süresi (toplam 3.4 saat) ile AWS fiyatlarından
hesaplandı. Frankfurt bölgesi (`eu-central-1`) için 10 Aralık 2026 tarihli fiyatlar şöyledir:

| Çalışan bir işçi | Saatlik fiyat |
|---|---:|
| 1 vCPU | $0.04656 |
| 2 GB bellek (2 × $0.00511) | $0.01022 |
| Genel IPv4 adresi | $0.00500 |
| **Toplam** | **$0.06178** |

**Daha çok işçi, işi hızlandırır ama çok daha pahalı yapmaz.** 4 işçinin dakikası 4 kat
pahalıdır ama iş çok daha erken biter. Fargate 1. tur için hesaplanan tutarlar:

| İşçi sayısı | Toplam süre | Video grubunun hesaplanan maliyeti |
|---:|---:|---:|
| 1 | 987.0 s | $0.0169 |
| 2 | 516.9 s | $0.0177 |
| 4 | 266.8 s | $0.0183 |
| 6 | 210.2 s | $0.0216 |

4 işçi, yalnızca %8 fazla maliyetle 3.70 kat hızlıdır. 6 işçide sondaki bekleme yüzünden maliyet
%28 artar.

**Maliyeti düşük tutmak için:**

- Sistem kullanılmadığında konteyner sayısı 0 yapılır.
- Saatlik ücreti olan NAT Gateway yerine konteynerlere genel IP adresi verilir.
- Hesapta aylık $5'lık bir bütçe uyarısı tanımlıdır. Uyarı haber verir, harcamayı kendisi
  durdurmaz.

## 7. Bilinen sınırlamalar

**Sistem**

- İşçi üçüncü (son) denemede *çökerse* `failed.json` yazılmaz ve durum `processing` olarak kalır.
  Çözüm olarak, hatalı iş kuyruğunu okuyup bu dosyayı yazan küçük bir program eklenebilir.
- API videoyu kaydettikten sonra, işi kuyruğa eklemeden çökerse video S3'te kalır ama
  dönüştürülmez. Kullanıcının videoyu yeniden yüklemesi gerekir.
- API'de kullanıcı girişi ve HTTPS yoktur. Bu yüzden API tek bir IP adresine açıktır. Gerçek
  kullanıcılar için ikisi de eklenmelidir.
- İşçi sayısı otomatik değişmez, elle veya ölçüm programıyla ayarlanır.
- Ayrı bir web arayüzü yoktur, API'nin kendi `/docs` sayfası kullanılır. API biten dosyaların
  adlarını verir ama indirme bağlantısı vermez.

**Ölçüm**

- Fargate'te yalnızca iki tur, laptopta her işçi sayısı için tek ölçüm vardır. Laptopta 4 işçi
  ölçümü kontrol için tekrarlandı ve 366.9 s yerine 388.7 s sürdü (%6 fark).
- Fargate'te CPU modeli seçilemedi. İki turda da eşit işlemcili bir 8 işçi ölçümü yoktur. Bu
  yüzden 6.94× ve 7.55× değerleri, 8 eşit işçiden beklenenden daha iyi görünür.
- Yalnızca 480p ve 20 kısa klip ölçüldü. Daha uzun videolarda veya daha büyük bir grupta sonuç
  farklı olabilir.

## 8. Kaynaklar

Ölçümde *Big Buck Bunny* filminden kesilen klipler kullanıldı: © 2008 Blender Foundation,
[www.bigbuckbunny.org](https://www.bigbuckbunny.org), lisans:
[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/). Film kliplere bölündü ve daha düşük
çözünürlüğe dönüştürüldü. Videolar bu depoda yer almaz.

## 9. Yapay zekâ kullanım beyanı

Bu projenin geliştirilmesinde, rapor taslağında ve video hazırlığında Claude ve Claude Code'dan yardım aldım. Kararları ben verdim ve sistemi AWS'ye kendim kurdum.
