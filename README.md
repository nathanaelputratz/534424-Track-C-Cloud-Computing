# Electronics Lab Equipment Loan API (Track C — Serverless)

**Nama:** Nathanael Satya Saputra  
**NIM:** 24/534424/TK/59236  

Serverless REST API untuk mencatat inventaris dan peminjaman alat laboratorium elektronika (*equipment loans*), dibangun dan diuji pada **AWS Academy Cloud Foundations – Sandbox** (region `us-east-1`).

---

## Arsitektur Akhir (*As-Built*)

<img width="6880" height="4240" alt="534424_AWSArchitecture_Track C" src="https://github.com/user-attachments/assets/1a9fec65-bb58-4340-be8b-39269eb69fde" />

```
Client (curl / Postman / Browser)
   │ HTTPS
   ▼
AWS Lambda Function URL (HTTPS, Auth: NONE)
   │ Invoke (HTTP payload v2.0)
   ▼
AWS Lambda — lab-equipment-handler (Python 3.12, Reserved Concurrency: 5)
   ├── IAM LabRole (STS temporary credentials, tanpa hardcoded access key)
   ├── Amazon S3 — lab-equipment-data (equipment/<id>.json, Block Public Access: ON, SSE-S3)
   └── Amazon CloudWatch Logs (/aws/lambda/lab-equipment-handler)
```

### Layanan AWS yang Digunakan (`us-east-1`, *AWS-Managed Network* tanpa Custom VPC)

| Layanan AWS | Resource / Konfigurasi | Peran |
| :--- | :--- | :--- |
| **AWS Lambda Function URL** | Endpoint HTTPS (`AuthType: NONE`) | Pintu masuk publik HTTPS (pengganti API Gateway) |
| **AWS Lambda** | `lab-equipment-handler` (`python3.12`, 128 MB, timeout 10s, Reserved Concurrency `5`) | Routing 5 endpoint CRUD, validasi input, logika peminjaman |
| **Amazon S3** | Bucket `lab-equipment-data` (`equipment/<uuid>.json`, privat, SSE-S3) | Penyimpanan persisten objek JSON (pengganti DynamoDB) |
| **AWS IAM** | Execution role `LabRole` | Pemberian izin baca/tulis S3 dan tulis CloudWatch Logs via STS |
| **Amazon CloudWatch** | `/aws/lambda/lab-equipment-handler` + Metrics | Pencatatan log eksekusi, error, durasi, dan metrik keberhasilan |

### Architecture Trade-offs

- **Serverless (Track C) vs. VM/Container (Track A/B):** Dipilih *serverless* karena beban API lab bersifat intermiten (*pay-per-use*), tidak memerlukan pengelolaan/patching OS server, skalabilitas otomatis, dan cepat dibangun ulang (*reproducible*). *Trade-off*-nya adalah adanya latensi *cold start* singkat saat container Lambda baru dibuat.
- **Adaptasi Sandbox (Amazon S3 + Lambda Function URL vs. DynamoDB + API Gateway):** Pada *AWS Academy Cloud Foundations – Sandbox*, izin `dynamodb:CreateTable` dan pembuatan API Gateway dibatasi (`AccessDeniedException`).
  - *Kelebihan:* Tetap 100% *serverless*, tanpa dependensi driver database eksternal (`boto3` bawaan Lambda), biaya sangat rendah, dan provisioning ulang hanya butuh < 1 menit.
  - *Keterbatasan & Mitigasi:* S3 tidak mendukung *query/secondary index* maupun *atomic conditional write* sekuat DynamoDB (cukup untuk skala inventaris lab kecil dengan 1 berkas per unit alat). Function URL tidak memiliki *stage throttling* maupun *authorizer* selengkap API Gateway, sehingga dimitigasi dengan **`Reserved Concurrency = 5`**, validasi input ketat dan proteksi field *immutable* di Lambda, serta *Block all public access* aktif pada bucket S3.

---

## Struktur Repositori & Dependensi

```
.
├── lambda/
│   └── lambda_function.py          # Handler CRUD, validasi input, Web UI, & integrasi S3
├── web/
│   └── index.html                  # Web App CRUD sederhana (disajikan pada GET /)
├── deploy/
│   ├── deploy.sh                   # Skrip AWS CLI reproducible untuk deployment
│   └── cleanup.sh                  # Skrip AWS CLI untuk teardown seluruh resource
├── tests/
│   ├── test_lambda_unit.py         # Unit test lokal Python (mock S3, tanpa AWS)
│   ├── test-api.sh                 # Uji end-to-end 8 skenario CRUD (curl)
│   ├── test-security.sh            # Uji keamanan aktif & validasi negatif (403/400/404)
│   └── test-persistence-recovery.sh # Uji persistensi cold-start & failure/recovery
├── requirements.txt                # Dependensi Python (boto3 bawaan Lambda Python 3.12)
├── .gitignore
└── README.md
```

**Prasyarat / Dependensi:**
- **Runtime AWS Lambda:** Python 3.12 (`boto3` dan `botocore` sudah tersedia bawaan; tercatat di [requirements.txt](requirements.txt) untuk referensi lokal).
- **Lingkungan Deploy & Uji:** AWS CLI v2 (aktif otomatis di AWS CloudShell / VS Code Lab IDE), `python3`, `curl`, dan `bash`.

---

## Entitas Data (`Equipment`)

Setiap unit alat disimpan sebagai objek JSON terpisah di S3 (`equipment/<id>.json`) dengan atribut:
`id` (UUID v4, *immutable*), `name`, `category` (`microcontroller` | `sensor` | `measurement` | `power` | `component` | `tool`), `assetTag`, `condition` (`good` | `fair` | `damaged`), `status` (`available` | `borrowed` | `maintenance`), `borrower` (wajib saat `borrowed`, otomatis dikosongkan saat `available`/`maintenance`), `dueDate`, `createdAt` (UTC ISO 8601, *immutable*).

## Daftar Endpoint API (Web UI + 4 Operasi CRUD, 5 Route)

| Operasi | Method | Path | Operasi S3 | Respons Utama |
| :--- | :--- | :--- | :--- | :--- |
| Web App UI | `GET` | `/` | - | `200 OK` (`text/html`) |
| Create | `POST` | `/equipment` | `PutObject` | `201 Created`, `400 Bad Request` |
| Read (all) | `GET` | `/equipment` | `ListObjectsV2` + `GetObject` | `200 OK` |
| Read (one) | `GET` | `/equipment/{id}` | `GetObject` | `200 OK`, `404 Not Found` |
| Update | `PUT` | `/equipment/{id}` | `GetObject` + `PutObject` | `200 OK`, `400 Bad Request`, `404 Not Found` |
| Delete | `DELETE` | `/equipment/{id}` | `DeleteObject` | `200 OK` (idempoten) |

---

## Langkah Deployment

Provisioning dibuat *reproducible* melalui [deploy/deploy.sh](deploy/deploy.sh):

1. Mulai sesi **AWS Academy Sandbox** di region `us-east-1`, lalu buka **AWS CloudShell** atau **VS Code Lab IDE**.
2. Clone repositori dan jalankan skrip deployment:
   ```bash
   git clone https://github.com/nathanaelputratz/534424-Track-C-Cloud-Computing.git
   cd 534424-Track-C-Cloud-Computing
   ./deploy/deploy.sh
   ```
3. Skrip otomatis membuat/memverifikasi:
   - Bucket S3 `lab-equipment-data` dengan *Block all public access* aktif dan enkripsi default SSE-S3.
   - Packaging `lambda/lambda_function.py` dan pembuatan/pembaruan Lambda `lab-equipment-handler` (`python3.12`, `LabRole`, timeout 10s, env `BUCKET_NAME=lab-equipment-data`).
   - Pengaturan *Reserved Concurrency* sebesar `5`.
   - Konfigurasi **Lambda Function URL** (`AuthType: NONE`) beserta permission publiknya, lalu mencetak `Function URL` siap uji.

---

## Pengujian/Testing

1. **Unit Test Lokal (tanpa memerlukan akun AWS aktif):**
   ```bash
   python3 -m unittest discover -s tests -p "test_*.py" -v
   ```
2. **Uji Fungsional CRUD End-to-End (8 langkah):**
   ```bash
   ./tests/test-api.sh https://<url-id>.lambda-url.us-east-1.on.aws
   ```
3. **Uji Keamanan Aktif & Validasi Negatif (`403` akses langsung S3, `400` input invalid, proteksi field *immutable*, `404` bersih):**
   ```bash
   ./tests/test-security.sh https://<url-id>.lambda-url.us-east-1.on.aws lab-equipment-data
   ```
4. **Uji Persistensi Data (*Cold Start*) & Kegagalan/Pemulihan (*Failure/Recovery*) — dijalankan di CloudShell / Lab IDE:**
   ```bash
   ./tests/test-persistence-recovery.sh lab-equipment-data
   ```

---

## Cleanup

Setelah seluruh pengujian dan perekaman video demo selesai, hapus seluruh resource AWS agar tidak ada resource berbayar yang tertinggal:

```bash
./deploy/cleanup.sh
```

Skrip [deploy/cleanup.sh](deploy/cleanup.sh) menghapus secara berurutan:
1. Konfigurasi Lambda Function URL (`lab-equipment-handler`).
2. Fungsi AWS Lambda `lab-equipment-handler`.
3. Seluruh objek di dalam bucket `lab-equipment-data` beserta bucket S3-nya.
4. CloudWatch Log Group `/aws/lambda/lab-equipment-handler`.

> **Catatan Sandbox:** Selain pembersihan eksplisit via `./deploy/cleanup.sh`, lingkungan *AWS Academy Cloud Foundations – Sandbox* juga secara otomatis menghapus seluruh resource saat sesi berakhir (*End Lab* / timer `0:00`).

---

## Keamanan & Kredensial
- Komunikasi API dan panggilan SDK ke S3 menggunakan HTTPS (TLS), data S3 terenkripsi saat disimpan (SSE-S3) dengan *Block all public access* aktif, dan akses Lambda menggunakan kredensial STS sementara dari `LabRole`.
