# Analisis State of the Art (SOTA) — AmbatuCode

> **Status dokumen:** diperbarui 28 Desember 2026. Dokumen ini menggantikan versi 2 Desember 2026 yang masih menyatakan model belum terintegrasi dan runtime hanya memakai `StubClassifier`.

## 1. Konteks Penilaian

AmbatuCode menyelesaikan tugas **keyword spotting (KWS) / limited-vocabulary speech recognition** untuk mengendalikan editor kode. Input berupa kata terisolasi dalam aliran audio, sedangkan output berupa satu dari 27 kelas: 25 kata perintah, `silence`, dan `unknown`. Ini berbeda dari automatic speech recognition (ASR) umum yang mentranskripsikan kalimat bebas.

Batasan desain project:

- speech recognition berjalan secara lokal;
- tidak memakai cloud speech API dan tidak memakai LLM;
- tidak memakai deep learning pada speech path;
- model harus dapat dipakai dalam pipeline streaming dengan latency rendah;
- kelas `silence` dan `unknown` harus ditangani agar tidak semua audio memicu aksi.

Karena itu, istilah SOTA dibedakan menjadi:

1. **SOTA penelitian untuk KWS/ASR umum**, yang saat ini banyak memakai deep neural network.
2. **Metode terbaik yang sesuai constraint project**, yaitu pipeline klasik berbasis MFCC dan classifier non-deep-learning.

## 2. Perubahan Kondisi Sejak Versi Lama

| Aspek | Versi lama (2 Des 2026) | Kondisi terkini (28 Des 2026) |
| --- | --- | --- |
| Jalur inference | Go masih memakai `StubClassifier`; artefak model belum tersambung ke runtime | Backend Python (`backend-python`) mengeksekusi fitur dan inference 5 model terlatih secara lokal; frontend dapat memilih model dari panel Voice Models |
| Kontrak fitur | Runtime Go 78 dimensi, artefak 273 dimensi | Jalur model memakai kontrak baru 273 dimensi (`feature_config.json`, `services/features.py`); Go tetap stub legacy 78 dimensi |
| ONNX Runtime | Artefak ONNX siap, runtime belum terintegrasi | `ModelRegistry` memuat `model.onnx` via `onnxruntime` dengan fallback `joblib` (catatan: runner masih mengasumsikan SVM, lihat §6) |
| Notebook training/evaluasi | Training script tidak ada di repository | `backend-python/ml_models/speechrecognition-finalproject.ipynb` berisi training, evaluasi, kalibrasi, WER, streaming, dan ekspor |
| Hasil model | SVM (RBF) 76,62% test accuracy | Ditambah **SVM (RBF) full 81,55% test accuracy** (81,15% macro-F1); kalibrasi threshold untuk semua model; WER klip dan streaming; keputusan operating point Random Forest + softmax threshold 0,26 |
| Lokasi artefak | `ml/model`, `ml/reports` | `backend-python/ml_models/`; folder `ml/` tidak lagi ada di working tree |
| Aksi editor | Handler terbatas | 8 aksi wired di `page.tsx` (run, stop, scroll, switch tab, select tab, undo/redo, toggle theme); 6 kata dikenali tetapi belum wired |

## 3. Metode, Teknologi, dan Keputusan Penggunaan

| Metode/teknologi | Relevansi | Status terkini | Alasan utama |
| --- | --- | --- | --- |
| MFCC + delta + delta-delta, pooling 273 | Representasi fitur klasik untuk KWS | **Dipakai** di training dan runtime Python (`services/features.py`) | Ringan, interpretabel, sesuai constraint non-deep-learning; parity dijaga dengan `golden_vectors.npz` |
| SVM dengan kernel RBF | Classifier klasik untuk fitur pooled | **Dipakai**, `svm.joblib` dan `svm_full.joblib` tersedia; entry `svm` di katalog runtime | Model paling akurat per klip: SVM full 81,55% test accuracy |
| Random Forest | Ensemble pohon klasik | **Dipakai**, `random_forest.joblib` dan diekspor sebagai `model.onnx` pada notebook terbaru | Tercepat di antara model akurat; dipilih untuk action firing dengan threshold 0,26 (test recall 54,31%, false trigger 5,69%, e2e 10,37 ms) |
| k-NN | Baseline nonparametrik | **Dipakai** sebagai pilihan runtime | Baseline pooled yang sederhana; akurasi 69,79% |
| GMM-HMM | Model sequence klasik | **Dipakai** sebagai pilihan runtime (experimental) | Memodelkan urutan frame; akurasi 64,37%, latency lebih tinggi |
| DTW templates | Baseline pencocokan template | **Dipakai** sebagai pilihan runtime (experimental) | Hanya 15,30% accuracy; tidak memadai untuk konfigurasi ini |
| Majority class | Baseline trivial | **Evaluasi saja** | Membuktikan model nyata jauh di atas prediksi trivial (4,30%) |
| Energy VAD (RMS/dBFS) | Segmentasi ucapan tanpa model | **Dipakai** di `services/audio_stream.py` dan Go legacy | Ringan, deterministik, tanpa deep learning/cloud |
| ONNX Runtime | Deployment model lintas platform | **Dipakai** di jalur model Python | Inference lokal cepat; notebook mencatat ONNX Runtime median 0,085 ms untuk model yang diekspor |
| Kalibrasi softmax / logistic regression | Mengatur confidence dan threshold | **Dipakai dalam evaluasi notebook** (`calibrators.joblib`, `calibration_all_models.csv`) | Mengukur trade-off recall vs false trigger; threshold dipilih dari validasi |
| BC-ResNet | Deep KWS efisien (top-1 98,0% v1 / 98,7% v2 menurut paper) | **Tidak dipakai** | Melanggar constraint no-deep-learning; split/kelas/evaluasi tidak setara |
| MatchboxNet | Deep KWS separable convolution | **Tidak dipakai** | Alasan constraint sama |
| Whisper / ASR general-purpose | Transkripsi bebas berbasis Transformer | **Tidak dipakai** | Tugas berbeda (bukan 27 kelas perintah), berat, deep learning, dan untuk kontrol editor false transcription langsung menjadi aksi salah |
| Neural VAD (mis. Silero VAD) | Deteksi ucapan berbasis model | **Tidak dipakai; energy VAD dipakai** | Sesuai constraint; dapat dipertimbangkan bila deep learning diizinkan |

## 4. Hasil Eksperimen Terbaru

### 4.1 Perbandingan Model (klip test, split resmi)

Sumber: `backend-python/ml_models/model_comparison.csv`. Dataset: Google Speech Commands v2, 25 perintah + `silence` + `unknown` = 27 kelas, 92.255 klip (train 73.848 / val 8.688 / test 9.719), fitur pooled 273 dimensi atau sequence 49×39.

| Model | Val macro-F1 | Test accuracy | Test macro-F1 | Inference (ms) | E2E (ms) | Ukuran (MB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **SVM (RBF) full** | **82,75%** | **81,55%** | **81,15%** | 30,90 | 36,84 | 119,31 |
| SVM (RBF) | 78,18% | 76,62% | 76,16% | 15,75 | 21,70 | 39,45 |
| Random Forest | 74,68% | 72,64% | 71,54% | 4,43 | 10,37 | 202,80 |
| k-NN | 70,77% | 69,79% | 68,03% | 25,09 | 31,03 | 81,23 |
| GMM-HMM | 67,37% | 64,37% | 65,71% | 66,19 | 72,14 | 0,25 |
| DTW templates | 17,31% | 15,30% | 15,71% | 8,35 | 14,30 | 1,45 |
| Majority class | 0,31% | 4,30% | 0,31% | 0,045 | 5,99 | 0,001 |

### 4.2 Kalibrasi dan Threshold

Sumber: `calibration_all_models.csv`. Label selalu argmax model; kalibrasi hanya mengubah confidence. Threshold dipilih dari validasi pada target false-trigger.

- Operating point terpilih pada notebook: **Random Forest + softmax, threshold 0,26** — validasi recall 59,21%; test recall 54,31%, wrong command 3,88%, false trigger 5,69%, e2e 10,37 ms.
- SVM full memimpin akurasi mentah (81,55%), tetapi pada threshold target false-trigger 5% hanya mencapai test recall 16,31% (softmax threshold 0,586) atau 47,28% (logistic threshold 0,696).
- SVM (RBF) 20k: test recall 10,57% (softmax 0,513) atau 37,38% (logistic 0,695).
- k-NN: test recall 42,63% (softmax 0,459) atau 40,59% (logistic 0,603).
- GMM-HMM: test recall 21,48% (softmax 0,791) atau 34,71% (logistic 0,669).
- DTW: test recall 7,78% / 11,32%.

Threshold 0,26 mengorbankan recall (banyak perintah benar ditolak) untuk menekan false trigger. Ini adalah trade-off yang harus dibaca bersama WER streaming.

### 4.3 WER

WER klip (`wer_clip.csv`, N = 8.999 klip perintah):

| Model | WER argmax | WER softmax | WER logistic |
| --- | ---: | ---: | ---: |
| SVM (RBF) full | **19,92%** | 84,04% | 53,26% |
| SVM (RBF) | 25,24% | 89,80% | 62,95% |
| Random Forest | 29,55% | **46,15%** | **47,27%** |
| k-NN | 32,46% | 57,64% | 59,73% |
| GMM-HMM | 38,47% | 78,90% | 65,53% |
| DTW templates | 88,94% | 92,64% | 89,07% |

WER streaming (`wer_stream.csv`, referensi = urutan perintah, hipotesis = perintah yang fired, edit distance):

| Model | −50 dBFS softmax | −50 dBFS logistic | −40 dBFS softmax | −40 dBFS logistic |
| --- | ---: | ---: | ---: | ---: |
| Random Forest | **46,00%** | 48,00% | **59,33%** | 57,67% |
| k-NN | 56,67% | 58,67% | 65,67% | 64,67% |
| SVM (RBF) full | 81,00% | 53,33% | 79,67% | 64,67% |
| SVM (RBF) | 87,00% | 64,00% | 86,00% | 73,33% |
| GMM-HMM | 76,67% | 65,33% | 81,00% | 68,33% |
| DTW templates | 89,00% | 86,67% | 92,00% | 90,00% |
| Majority class | 100,00% | 100,00% | 100,00% | 100,00% |

### 4.4 Streaming Simulation

Sumber: output notebook §11, model Random Forest + softmax threshold 0,26, VAD hangover 200 ms, chunk 250 ms, 40 kata uji.

| Noise | Segment ditemukan | Top-1 benar | Fired benar | Unknown ditolak | False fire di luar kata | Latency median | Latency p95 | Processing median |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| −50 dBFS | 100,0% | 66,7% | 33,3% | 100,0% | 0 | 351,95 ms | 450,74 ms | 13,41 ms |
| −40 dBFS | 93,3% | 53,3% | 36,7% | 100,0% | 0 | 315,99 ms | 437,25 ms | 10,27 ms |

Latency didominasi VAD hangover + chunk penutup, bukan inference model.

### 4.5 Analisis Error

- **Substitusi fonetik:** `no→go` (44), `go→no` (35), `forward→four` (27), `two→go` (24), `go→down` (23), `off→up` (20).
- **Kelas tersulit:** `unknown` F1 0,549; `learn` 0,682; `go` 0,710; `forward` 0,711; `no` 0,711.
- **Deletion** akibat threshold mendominasi WER threshold (3.763 deletion dari 4.153 error RF softmax).
- **Insertion** dari `silence`/`unknown` relatif kecil (41 untuk RF softmax).
- **Klip nyata:** tiga klip `backward` pada `golden_outputs.json` diprediksi `yes` (0,2184), `left` (0,1441), dan `no` (0,2734).

## 5. SOTA Modern yang Tidak Dipakai

### 5.1 BC-ResNet dan MatchboxNet

Keduanya adalah SOTA efisien untuk KWS berbasis deep learning. BC-ResNet melaporkan top-1 98,0% pada Speech Commands v1 dan 98,7% pada v2 (paper Kim et al., 2021); MatchboxNet adalah CNN residual 1D time-channel separable (Majumdar & Ginsburg, 2020).

Keduanya **tidak dipakai** karena:

1. keduanya deep neural network dan melanggar constraint speech path project;
2. membutuhkan pipeline training/augmentasi/deployment neural yang berbeda;
3. angka paper tidak dapat dibandingkan langsung dengan 81,55% project karena perbedaan jumlah kelas (27 kelas termasuk `silence`/`unknown` sintetis), split, perlakuan data, dan protokol evaluasi;
4. clip accuracy tinggi tidak otomatis menyelesaikan VAD, threshold, false activation, dan latency streaming di AmbatuCode.

### 5.2 Whisper dan ASR general-purpose

Whisper relevan untuk transkripsi bebas/multilingual, tetapi tidak dipakai karena output AmbatuCode adalah label perintah, bukan kalimat; Whisper berat dan deep learning; serta untuk kontrol editor false transcription langsung menjadi aksi salah. Whisper baru relevan jika ruang lingkup diperluas menjadi diktasi kode/perintah bahasa alami.

### 5.3 Neural VAD

Neural VAD (mis. Silero) dapat meningkatkan robustness terhadap noise non-stasioner, tetapi tidak dipakai karena constraint no-deep-learning. Energy VAD tetap pilihan saat ini; evaluasi noise dan tuning threshold lebih penting daripada mengganti VAD.

## 6. Posisi AmbatuCode terhadap SOTA dan Gap Terkini

Posisi yang akurat:

- **Sisi riset umum:** AmbatuCode tidak memakai SOTA neural KWS/ASR karena constraint project memilih pendekatan klasik.
- **Sisi eksperimen internal:** SVM (RBF) full adalah model klasik terbaik untuk akurasi klip (81,55% test accuracy, 81,15% macro-F1). Random Forest + softmax threshold 0,26 adalah konfigurasi terbaik untuk action firing/WER threshold pada eksperimen ini.
- **Sisi rekayasa sistem:** project sudah memiliki local inference Python, streaming WebSocket, energy VAD, feature-contract validation, perbandingan model, confidence calibration, threshold/rejection, ONNX Runtime, golden vectors, dan notebook reproducible. Ini adalah praktik rekayasa yang relevan walaupun bukan SOTA algoritmik.
- **Sisi kesesuaian real-time:** sistem melakukan streaming audio dan inference selama percakapan berlangsung, tetapi mengeluarkan **satu hasil per segmen setelah VAD menutup segmen**. Sistem belum menghasilkan partial/intermediate transcription kata-per-kata saat pengguna masih berbicara. Ini adalah gap utama terhadap definisi real-time tugas yang menekankan partial transcription.
- **Sisi produk:** aplikasi dapat menjalankan 5 model dari UI dan 8 aksi editor wired; namun belum ada partial transcription, recall aksi baru ~54%, dan artefak terbaru belum sepenuhnya cocok dengan runtime.

### Gap integrasi yang perlu diselesaikan

Notebook terbaru mengekspor **Random Forest + softmax threshold 0,26** sebagai `model.onnx` dan memperbarui `labels.json` (`confidence_threshold: 0.26`, `score_scale: null`, `scores_are_probabilities: true`). Runtime saat ini masih:

1. menamai runner ONNX `SVM (RBF, ONNX)` dan membaca output #2 sebagai skor SVM;
2. memanggil `float(label_config.get("score_scale", ...))`, yang dapat gagal ketika `score_scale` bernilai `null`;
3. menandai SVM sebagai model `recommended` di fallback metadata frontend dan memakai threshold fallback 0,525;
4. belum memasukkan `svm_full` ke katalog pilihan model;
5. membaca metrik dari `ml/reports/model_comparison.csv`, padahal folder `ml/` sudah tidak ada; CSV kini berada di `backend-python/ml_models/`;
6. mempertahankan command map lama yang memuat `confirm`, `cancel`, `toggle_focus_mode`, `toggle_task_chunking`, dan `toggle_chat_panel` yang belum wired di UI.

## 7. Rekomendasi

1. **Selaraskan kontrak model dan runtime:** dukung `scores_are_probabilities` dan `score_scale: null` di `ModelRegistry`; buat runner ONNX generik untuk Random Forest; arahkan pembacaan metrik ke `backend-python/ml_models/model_comparison.csv`; tambahkan `svm_full` ke katalog.
2. **Perbarui metadata UI:** sesuaikan model recommended, threshold, dan fallback dengan hasil notebook terbaru.
3. **Tutup gap real-time:** tambahkan partial/intermediate transcription atau kandidat sementara selama segmen berlangsung, atau perluas ruang lingkup ke ASR kata beruntun jika definisi tugas menuntut partial transcript.
4. **Tingkatkan operating point:** tuning threshold/VAD pada data mikrofon nyata; pertimbangkan kalibrasi logistic untuk SVM/RF; evaluasi false trigger dan missed command di luar Speech Commands.
5. **Wire atau bersihkan aksi editor:** hilangkan aksi yang tidak dipakai atau implementasikan handler-nya.
6. **Perluas evaluasi:** variasi speaker, aksen, kecepatan bicara, mikrofon, jarak, dan noise non-stasioner; user testing minimal 5 target user.
7. **Deep KWS sebagai pengembangan lanjutan:** BC-ResNet atau MatchboxNet hanya jika constraint no-deep-learning dicabut, dan harus dibandingkan pada split 27 kelas yang sama.
8. **Reprodusibilitas:** sediakan skrip training standalone di luar notebook dan dokumentasikan unduhan dataset.

## 8. Referensi

1. Warden, P. (2018). *Speech Commands: A Dataset for Limited-Vocabulary Speech Recognition*. arXiv:1804.03209.
2. Kim, B., Chang, S., Lee, J., & Sung, D. (2021). *Broadcasted Residual Learning for Efficient Keyword Spotting*. INTERSPEECH 2021. arXiv:2106.04140.
3. Majumdar, S., & Ginsburg, B. (2020). *MatchboxNet: 1D Time-Channel Separable Convolutional Neural Network Architecture for Speech Commands Recognition*. INTERSPEECH 2020. arXiv:2004.08531.
4. Radford, A., et al. (2022). *Robust Speech Recognition via Large-Scale Weak Supervision* (Whisper). arXiv:2212.04356.
5. Davis, S., & Mermelstein, P. (1980). *Comparison of Parametric Representations for Monosyllabic Word Recognition in Continuously Spoken Sentences*. IEEE Transactions on Acoustics, Speech, and Signal Processing.
6. ONNX Runtime. *Cross-platform machine-learning model accelerator*. https://onnxruntime.ai/docs/
7. Dokumentasi internal: `backend-python/ml_models/speechrecognition-finalproject.ipynb`, `backend-python/ml_models/feature_config.json`, `backend-python/ml_models/labels.json`, `backend-python/ml_models/model_comparison.csv`, `backend-python/ml_models/calibration_all_models.csv`, `backend-python/ml_models/wer_clip.csv`, `backend-python/ml_models/wer_stream.csv`, `docs/LAPORAN_FINAL.md`.
