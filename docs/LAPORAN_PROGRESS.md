# Laporan Progress Final Project — AmbatuCode

## 1. Ringkasan Project

**AmbatuCode** adalah editor kode berbasis web yang dapat dikendalikan menggunakan perintah suara. Project ini dibuat untuk final project mata kuliah Speech Recognition. Fokus utamanya adalah **keyword spotting/limited-vocabulary speech recognition**, bukan transkripsi ucapan bebas. Pengguna dapat mengucapkan kata seperti `go`, `stop`, `up`, `down`, `left`, `right`, `backward`, `forward`, atau `visual` untuk menjalankan aksi pada editor.

Alur sistem yang dirancang adalah:

1. Browser menangkap suara melalui mikrofon.
2. Audio diubah menjadi mono, 16 kHz, PCM 16-bit little-endian, lalu dikirim melalui WebSocket.
3. Backend Go melakukan voice activity detection (VAD), ekstraksi fitur MFCC, klasifikasi kata, dan pemetaan hasil menjadi aksi editor.
4. Backend mengirimkan label, confidence, kandidat top-k, dan aksi dalam format JSON.
5. Frontend menerima hasil tersebut dan menjalankan aksi yang tersedia pada editor.

Pendekatan speech recognition pada project ini sengaja menggunakan **machine learning klasik, tanpa deep learning dan tanpa cloud speech API**. Audio juga tidak disimpan oleh pipeline suara.

## 2. Tujuan dan Ruang Lingkup

Tujuan project adalah membangun sistem yang dapat:

- mengenali kosakata perintah yang terbatas secara lokal;
- mengubah hasil pengenalan menjadi aksi nyata pada editor kode;
- memberikan confidence dan alasan ketika suatu hasil tidak menimbulkan aksi;
- menolak kelas `silence` dan `unknown` agar tidak semua suara dianggap sebagai perintah;
- menyediakan pipeline streaming yang dapat diuji dari mikrofon sampai aksi editor;
- membandingkan beberapa model klasik menggunakan metrik yang terdokumentasi.

Ruang lingkup project bukan pengenalan kalimat panjang, asisten suara percakapan, atau dictation bebas. Oleh karena itu, model dilatih untuk klasifikasi kata terisolasi berbasis Google Speech Commands v2.

## 3. Progress yang Sudah Dicapai

### 3.1 Frontend dan interaksi pengguna

Bagian berikut sudah tersedia dalam kode:

- antarmuka editor berbasis Next.js, TypeScript, dan Monaco Editor;
- panel kontrol suara dengan status koneksi, status mendengarkan, hasil label, confidence, alasan keputusan, dan aksi;
- akses mikrofon menggunakan Web Audio API;
- resampling audio ke 16 kHz dan konversi float menjadi PCM 16-bit;
- pengiriman audio secara streaming melalui WebSocket;
- mekanisme reconnect, penanganan izin mikrofon, dan pesan error;
- pengiriman kontrol `flush` ketika pengguna berhenti merekam;
- handler untuk menjalankan file, menggulir editor, berpindah atau memilih tab, undo/redo, dan mengganti tema.

Implementasi utamanya terdapat di `frontend/src/components/editor/VoicePanel.tsx` dan `frontend/src/app/page.tsx`.

### 3.2 Backend streaming dan pemrosesan audio

Backend Go sudah menyediakan:

- endpoint WebSocket `/ws/voice`;
- pembacaan streaming PCM 16-bit mono 16 kHz;
- VAD berbasis energi dengan estimasi noise floor, hysteresis, pre-roll, tail, hangover, dan batas durasi ucapan;
- ekstraksi 13 MFCC beserta delta dan delta-delta sehingga menghasilkan 39 kanal;
- pooling mean dan standard deviation menjadi vektor 78 dimensi pada pipeline runtime saat ini;
- antarmuka `Classifier` yang memisahkan ekstraksi fitur dari implementasi model;
- validasi kontrak output berupa label, confidence, top-k, dan inference time;
- command mapper dengan confidence threshold dan alasan seperti `mapped`, `below_threshold`, `no_action_word`, atau `unknown_label`;
- pengiriman hasil klasifikasi dan aksi ke frontend dalam format JSON.

Implementasi terdapat di `backend-go/voice/`, `backend-go/handlers/voice.go`, dan `backend-go/main.go`.

### 3.3 Command mapping dan backend Python

- Command map JSON digunakan bersama oleh implementasi Python dan Go sehingga definisi kata dan aksi tidak perlu ditulis dua kali.
- Backend Python menyediakan kontrak classifier dan deterministic stub untuk pengujian.
- Stub pada Python dan Go menggunakan algoritma yang konsisten untuk menguji pipeline tanpa bergantung pada kualitas model.
- FastAPI tetap menyediakan layanan pendukung editor/file sesuai struktur aplikasi.

Perlu dibedakan bahwa **StubClassifier hanya alat pengujian, bukan speech recognizer**. Output stub tidak merepresentasikan isi ucapan pengguna.

### 3.4 Dataset, fitur, dan model yang sudah dilatih

Artefak pelatihan di folder `ml/` sudah mencakup:

- Google Speech Commands v2 dengan subset 25 kata perintah;
- tambahan kelas `silence` dan `unknown`, sehingga totalnya 27 kelas;
- fitur 13 MFCC + delta + delta-delta;
- cepstral mean normalization per ucapan;
- pooling mean, standard deviation, dan mean dari lima segmen temporal menjadi 273 fitur;
- standardisasi fitur menggunakan `StandardScaler`;
- model SVM dengan kernel RBF, Random Forest, k-NN, GMM-HMM, DTW templates, dan majority-class baseline;
- ekspor SVM-RBF ke ONNX, dengan scaler sudah termasuk di dalam graph;
- model comparison, per-class F1, threshold operating points, dan streaming evaluation;
- golden vectors untuk membantu validasi kesesuaian ekstraksi fitur saat integrasi.

Dengan demikian, project tidak berhenti pada satu model, tetapi sudah memiliki baseline dan perbandingan beberapa pendekatan klasik.

## 4. Hasil Evaluasi Model

Berdasarkan `ml/reports/model_comparison.csv`, model dipilih menggunakan validation macro-F1, sedangkan accuracy dan macro-F1 berikut dihitung pada held-out test split.

| Model | Validation macro-F1 | Test accuracy | Test macro-F1 | Inference | End-to-end |
| --- | ---: | ---: | ---: | ---: | ---: |
| **SVM (RBF)** | **78,18%** | **76,62%** | **76,16%** | **16,66 ms** | **23,17 ms** |
| Random Forest | 74,68% | 72,64% | 71,54% | 5,08 ms | 11,59 ms |
| k-NN | 70,77% | 69,79% | 68,03% | 23,56 ms | 30,08 ms |
| GMM-HMM | 67,37% | 64,37% | 65,71% | 57,67 ms | 64,18 ms |
| DTW templates | 17,31% | 15,30% | 15,71% | 8,14 ms | 14,65 ms |
| Majority class | 0,31% | 4,30% | 0,31% | 0,04 ms | 6,56 ms |

SVM-RBF saat ini menjadi kandidat utama karena menghasilkan validation macro-F1, test accuracy, dan test macro-F1 terbaik di antara model yang dibandingkan. Random Forest tetap berguna sebagai alternatif apabila inference time diprioritaskan.

Selain evaluasi per klip, evaluasi streaming sudah dilakukan. Pada noise -50 dBFS, 73,33% klip perintah memperoleh prediksi top-1 yang benar, tetapi hanya 3,33% yang berhasil melewati seluruh firing path. Pada -40 dBFS, angkanya masing-masing 60,00% dan 6,67%. Tidak ditemukan false fire di luar kata pada kedua skenario tersebut, tetapi terdapat segmentasi tambahan/terpecah. Hasil ini menunjukkan bahwa confidence threshold dan keputusan streaming masih terlalu konservatif. Angka clip-level accuracy belum dapat dianggap sebagai performa akhir aplikasi.

## 5. Hasil Pengujian Saat Laporan Dibuat

Pemeriksaan berikut dijalankan terhadap kondisi repository saat ini:

| Pemeriksaan | Hasil |
| --- | --- |
| `go test ./...` pada `backend-go` | Lulus; paket `handlers` dan `voice` berhasil diuji |
| `pytest` pada `backend-python` | **199 passed**, dengan 3 warning terkait deprecations/package support |
| `npm run type-check` pada `frontend` | Lulus tanpa TypeScript error |

Pengujian tersebut meningkatkan keyakinan terhadap kontrak, mapper, stub, MFCC, streaming, dan route yang telah diuji. Namun, pengujian unit tidak menggantikan user acceptance test dengan mikrofon, pembicara, dan kondisi noise yang beragam.

## 6. Status Aktual dan Kendala Utama

Walaupun model sudah dilatih dan pipeline aplikasi sudah tersedia, **model SVM-RBF belum terhubung ke runtime Go**. `newVoiceClassifier()` pada `backend-go/main.go` masih membuat `StubClassifier`.

Kendala integrasinya adalah perbedaan kontrak berikut:

| Aspek | Runtime Go saat ini | Artefak model di `ml/` |
| --- | --- | --- |
| Dimensi fitur | 78 | 273 |
| Jumlah kelas | 37 | 27 |
| Window MFCC | Hamming | Hann periodic |
| Mel filter | 26 | 40 |
| FFT | 512 | 400 |
| Delta | Lebar 2 | Lebar 9 |
| Normalisasi | Kontrak lama | CMN per ucapan + scaler pada ONNX |
| Pooling | Mean + std | Mean + std + mean lima segmen |
| Confidence threshold | 0,75 | 0,525 dengan kalibrasi score |

Model tidak dapat langsung dipasang hanya dengan mengganti satu objek classifier. Ekstraksi fitur, urutan label, decision rule, threshold, dan command map harus diselaraskan terlebih dahulu.

Selain itu, command map masih memuat beberapa aksi lama seperti `toggle_focus_mode`, `confirm`, `cancel`, `toggle_task_chunking`, dan `toggle_chat_panel`, sedangkan handler frontend saat ini belum mengeksekusi aksi-aksi tersebut. Daftar perintah perlu disesuaikan dengan ruang lingkup UI terbaru.

Dokumentasi juga mencatat bahwa training script tidak berada di repository. Artefak dan kontrak fiturnya tersedia, tetapi reproduksi pelatihan dari awal belum dapat dilakukan hanya dari isi repository ini.

## 7. Rencana Penyelesaian

Prioritas pekerjaan berikutnya adalah:

1. **Menyatukan kontrak fitur.** Menyesuaikan implementasi Go dengan `feature_config.json` atau menjalankan ekstraksi dan inferensi melalui Python sidecar.
2. **Mengintegrasikan model ONNX.** Menggunakan ONNX Runtime melalui binding Go atau sidecar Python, kemudian menggantikan stub hanya setelah parity test lulus.
3. **Menyelaraskan output model.** Menggunakan 27 label dari `labels.json`, argmax score, softmax dengan score scale, dan threshold yang sesuai.
4. **Memvalidasi numerical parity.** Membandingkan hasil pre-processing, MFCC, pooling, dan prediksi dengan `ml/testdata/golden_vectors.npz`.
5. **Memperbaiki streaming decision.** Menyetel VAD, window satu detik, threshold, dan rejection berdasarkan command recall serta false-trigger rate, bukan hanya accuracy per klip.
6. **Merapikan aksi editor.** Menghapus aksi lama atau menambahkan handler yang benar-benar diperlukan, lalu menguji setiap perintah dari suara sampai efek UI.
7. **Melakukan evaluasi pengguna.** Menguji beberapa pembicara, jarak mikrofon, kecepatan ucapan, dan kondisi noise; mencatat accuracy, false activation, missed command, serta latency.
8. **Melengkapi reprodusibilitas.** Menambahkan training/evaluation script dan dependensi yang diperlukan agar artefak model dapat dibangun ulang.

## 8. Kesimpulan

Progress AmbatuCode sudah mencakup frontend editor, streaming mikrofon, backend WebSocket, VAD, ekstraksi MFCC, command mapping, model training artifacts, serta evaluasi beberapa model klasik. SVM-RBF merupakan hasil terbaik dalam eksperimen internal dengan test accuracy 76,62% dan test macro-F1 76,16%. Pengujian Go, Python, dan TypeScript juga berhasil.

Tahap terpenting yang masih tersisa adalah **integrasi model terlatih ke pipeline runtime dan perbaikan performa streaming**. Oleh karena itu, status yang paling akurat adalah bahwa fondasi aplikasi dan artefak model sudah tersedia, tetapi pengenalan suara end-to-end dengan model nyata belum dapat dinyatakan selesai selama runtime masih menggunakan StubClassifier.

## 9. Bukti Utama di Repository

- `README.md` — gambaran sistem, tech stack, dan batasan integrasi.
- `backend-go/voice/` — VAD, MFCC, streaming, classifier contract, stub, dan mapper.
- `backend-go/handlers/voice.go` — WebSocket voice protocol.
- `frontend/src/components/editor/VoicePanel.tsx` — akuisisi mikrofon dan tampilan hasil.
- `frontend/src/app/page.tsx` — eksekusi aksi editor.
- `ml/model/` — model, scaler, feature contract, dan label contract.
- `ml/reports/` — hasil evaluasi model, threshold, per-class F1, dan streaming.
- `docs/MIGRATION_NOTES.md` — riwayat implementasi pipeline dan keputusan teknis sebelumnya.
