# Technical Report — AmbatuCode
## A Real-Time, Local Keyword-Speech Recognition Application for a Voice-Controlled Code Editor

**Mata kuliah:** COMP6822001 — Speech Recognition  
**Final Project:** Building a Real-Time Speech Recognition Application  
**Nama / NIM:** `<isi>`  
**Kelas:** `<isi>`  
**Tanggal:** `<isi>`

> **Catatan ruang lingkup laporan.** Dokumen ini mencakup seluruh bagian Technical Report (Introduction, Speech Recognition Fundamentals, System Design, Implementation, Technical Experiment, Discussion, Conclusion, dan Required Evidence), **kecuali data User Testing**. Bagian 6 sengaja disediakan sebagai template agar diisi oleh penulis setelah pengujian pengguna melakukan minimal 5 target user. Tidak ada data partisipan, skor, atau feedback yang dikarang di laporan ini.

---

## Ringkasan Eksekutif

**AmbatuCode** adalah editor kode berbasis web yang dikendalikan dengan perintah suara lokal. Pengguna mengucapkan kata perintah tunggal (`go`, `stop`, `up`, `down`, `left`, `right`, `backward`, `forward`, `visual`, angka `zero`–`nine`, dan beberapa kata lain) lalu sistem mengenali kata tersebut dan menjalankannya sebagai aksi editor: menjalankan file aktif, menghentikan eksekusi, menggulir, berpindah tab, undo/redo, memilih tab, dan mengganti tema.

Sistem ini adalah **limited-vocabulary speech recognition / keyword spotting (KWS)**, bukan transkripsi kalimat bebas. Pendekatan speech path sengaja klasik dan lokal: **MFCC + delta + delta-delta**, pooling 273 dimensi, lalu classifier non-deep-learning (SVM-RBF, Random Forest, k-NN, GMM-HMM, DTW). Tidak ada cloud speech API, tidak ada LLM, dan tidak ada model deep learning pada jalur suara.

Hasil eksperimen terbaru pada dataset Google Speech Commands v2 (25 kata perintah + `silence` + `unknown` = 27 kelas, split resmi 73.848/8.688/9.719 klip):

- Akurasi klip terbaik: **SVM (RBF) full — 81,55% accuracy, 81,15% macro-F1**, end-to-end 36,84 ms per klip.
- Model yang dipilih untuk *action firing* dengan target false-trigger 5% pada validasi: **Random Forest + softmax, threshold 0,26** — test command recall 54,31%, wrong command 3,88%, false trigger 5,69%, end-to-end 10,37 ms.
- WER klip terendah pada konfigurasi threshold: **Random Forest + softmax — 0,4615**; WER streaming pada noise −50 dBFS juga terendah untuk Random Forest + softmax (**0,46**).
- Latency streaming (VAD-end ke hasil) pada simulasi: **median 316–352 ms, p95 437–451 ms**; waktu proses model 10–13 ms.
- Aplikasi berjalan lokal melalui WebSocket streaming audio 16 kHz PCM16, energy VAD, dan inference Python/FastAPI. Panel Voice Models dapat memilih 5 model terlatih; engine Go tetap menyediakan stub deterministik untuk menguji aksi editor tanpa mikrofon.

Keterbatasan utama yang diakui: sistem menghasilkan **satu hasil per segmen ucapan setelah VAD menutup segmen**, bukan partial transcription kata-per-kata saat pengguna masih berbicara. Bagian ini dibahas terbuka di §1.7, §3.7, §5.6, dan §7.

---

## 1. Introduction

### 1.1 Background

Speech recognition memungkinkan manusia berinteraksi dengan komputer menggunakan suara. Pada aplikasi praktis, dibedakan dua keluarga tugas:

1. **Automatic Speech Recognition (ASR) umum** — mengubah kalimat bebas menjadi teks, biasanya membutuhkan model besar dan kosakata luas.
2. **Keyword Spotting (KWS) / limited-vocabulary recognition** — mengenali sejumlah kecil kata perintah dari audio streaming dengan latency rendah dan biaya komputasi kecil.

AmbatuCode memilih KWS karena tujuan aplikasinya bukan mendikte kode, melainkan memberi perintah singkat ke editor. Perintah kata tunggal lebih mudah dijalankan lokal, deterministik, dan hemat sumber daya.

Aplikasi juga mengikuti batasan tugas: speech recognition harus dijalankan **secara lokal**, tanpa external speech API. Seluruh inferensi berjalan di backend Python lokal (`backend-python`) dengan artefak model yang tersimpan di repository.

### 1.2 Real-World Problem

Saat menulis atau mendemonstrasikan kode, pengguna sering harus berpindah tangan antara keyboard, mouse, dan shortcut untuk menjalankan file, menghentikan program, berpindah tab, atau menggulir. Pada sesi praktikum dan demo, perpindahan ini mengganggu alur presentasi. Bagi pengguna dengan keterbatasan mobilitas tangan, kontrol editor tanpa keyboard juga membantu aksesibilitas.

Aplikasi ini menyelesaikan masalah tersebut dengan menyediakan kontrol editor hands-free berbasis perintah suara lokal, sehingga pengguna dapat mengoperasikan editor tanpa melepas fokus dari layar.

### 1.3 Target User

Target user yang ditetapkan (dan akan diuji pada Bagian 6):

- **Target utama:** mahasiswa tahun 1–2 program studi Informatika/Sistem Informasi yang mengikuti mata kuliah pemrograman dan mengerjakan tugas coding di laptop pribadi.
- **Target sekunder:** dosen atau asisten praktikum pemrograman yang mendemonstrasikan kode di kelas/lab.

Karakteristik relevan: terbiasa menggunakan browser dan editor kode, memiliki mikrofon laptop, dan membutuhkan kontrol cepat saat coding atau demo. Pengujian pengguna wajib melibatkan minimal 5 orang dari kelompok ini (lihat §6).

### 1.4 User Problem

1. Pengguna harus memakai keyboard/mouse untuk aksi editor yang sering dan berulang.
2. Saat mendemokan kode, pengguna harus memilih menu atau shortcut sambil berbicara/menjelaskan.
3. Pengguna dengan keterbatasan gerak tangan membutuhkan cara lain untuk menjalankan perintah editor.
4. Perintah suara harus dijalankan **lokal dan cepat**, tanpa mengirim audio ke layanan cloud.

### 1.5 Problem Statement

Bagaimana membangun aplikasi editor kode yang menerima audio mikrofon secara streaming, menjalankan speech recognition lokal untuk kosakata perintah terbatas, lalu memetakan hasilnya menjadi aksi editor yang nyata dengan latency rendah dan tingkat false trigger yang terkendali?

### 1.6 Project Objectives

1. Membangun aplikasi web yang menerima input mikrofon secara kontinu dan mengirim audio ke backend lokal melalui WebSocket.
2. Mengimplementasikan pipeline speech recognition lokal berbasis MFCC dan classifier klasik tanpa external speech API.
3. Mengenali 25 kata perintah editor dan menolak kelas `silence` serta `unknown`.
4. Memetakan hasil pengenalan menjadi aksi editor yang dapat dijalankan (run, stop, scroll, switch tab, select tab, undo/redo, toggle theme).
5. Membandingkan beberapa model klasik dengan metrik kuantitatif (accuracy, macro-F1, WER) dan metrik real-time (feature latency, inference latency, end-to-end latency, streaming latency).
6. Melakukan error analysis dan evaluasi pengguna terhadap target user nyata (Bagian 6 diisi penulis).

### 1.7 Project Scope

**Termasuk dalam ruang lingkup:**

- KWS 27 kelas: 25 kata perintah + `silence` + `unknown`.
- Audio mono 16 kHz PCM16 streaming melalui WebSocket.
- Energy VAD tanpa deep learning.
- Lima model klasik yang dapat dipilih dari UI: SVM (RBF), Random Forest, k-NN, GMM-HMM, DTW.
- Aksi editor: `execute_active_file`, `stop_execution`, `scroll`, `switch_tab`, `select_tab_0..9`, `undo`, `redo`, `toggle_theme`.
- Evaluasi offline (klip) dan simulasi streaming.

**Tidak termasuk:**

- Transkripsi kalimat bebas atau diktasi kode.
- Perintah suara bahasa alami (multi-kata).
- Model deep learning (Whisper, BC-ResNet, MatchboxNet) atau cloud API.
- Partial transcription kata-per-kata saat pengguna masih berbicara. Sistem memproses satu kata/segmen yang ditutup oleh VAD, lalu mengirim satu hasil. Ini adalah bentuk real-time command recognition, bukan continuous partial transcription seperti pada definisi tugas umum. Keterbatasan ini dicatat sebagai gap utama di §7.7.
- Aksi `confirm`, `cancel`, `toggle_focus_mode`, `toggle_task_chunking`, `toggle_chat_panel` masih dikenali labelnya, tetapi tidak memiliki efek UI pada build ini.

---

## 2. Speech Recognition Fundamentals

### 2.1 Konsep Dasar

- **Speech signal:** audio digital hasil sampling gelombang suara; pada proyek ini 16.000 sampel/detik, mono, 16-bit signed little-endian (PCM16).
- **Feature extraction:** mengubah waveform menjadi representasi ringkas. Proyek memakai MFCC, delta, dan delta-delta.
- **Classifier:** memetakan vektor fitur ke salah satu kelas kata.
- **Vocabulary / closed set:** hanya 27 kelas yang dikenal; kata di luar 25 perintah dilatih sebagai `unknown`, dan audio hening/noise sebagai `silence`.
- **Voice Activity Detection (VAD):** menentukan kapan ucapan mulai dan berakhir berdasarkan energi, agar hanya segmen ucapan yang diklasifikasi.
- **Confidence & threshold:** classifier menghasilkan skor/probabilitas; aksi hanya dijalankan jika label bukan `silence`/`unknown` dan confidence melewati threshold.
- **Latency:** waktu dari audio/speech selesai sampai hasil tersedia. Komponennya: feature extraction, inference model, VAD hangover, penantian chunk, dan jaringan lokal.

### 2.2 Speech Processing pada Proyek

Feature contract resmi ada di `backend-python/ml_models/feature_config.json` dan dicerminkan oleh `backend-python/services/features.py`:

| Komponen | Nilai |
| --- | --- |
| Sample rate | 16.000 Hz, mono |
| Clip | 1 detik (16.000 sampel) |
| Window | 25 ms (400 sampel), Hann periodik |
| Hop | 10 ms (160 sampel) |
| FFT | 400 titik |
| Mel filter | 40 filter Slaney, 0–8.000 Hz |
| Log | `power_to_db`, ref 1.0, top_db 80 |
| MFCC | 13 koefisien, DCT-II orthonormal |
| Normalisasi | Cepstral Mean Normalization (CMN) per utterance |
| Delta | Orde 1 dan 2, width 9 (Savitzky–Golay, mode interp) |
| Shape sequence | `(98 frame, 39 kanal)` |
| Pooling | mean + std + mean 5 segmen temporal per kanal → **273 fitur** |
| Word centering | RMS energy threshold (rel 0.08, abs floor 0.002); ucapan digeser ke tengah klip 1 detik |

Untuk model sequence (GMM-HMM, DTW), input berupa sequence 39 kanal dengan frame step 2 (setiap 20 ms, 49 frame) dan normalisasi global dari `seq_norm.npz`.

### 2.3 Speech Recognition Pipeline

```
Mikrofon (browser)
   ↓ AudioWorklet 2048 frame + resample 16 kHz
PCM16LE binary via WebSocket
   ↓
Buffer PCM → frame 10 ms
   ↓
Energy VAD (noise floor adaptif, hysteresis)
   ↓ segmen ucapan ditutup (silence 300 ms / max 2 s / flush)
Potong window 1 detik berpusat pada segmen
   ↓
Word centering → Mel spectrogram → log → MFCC 13
   ↓ CMN → delta + delta-delta (39 kanal)
   ├─ pooled 273 fitur → SVM / Random Forest / k-NN
   └─ sequence (49×39) → GMM-HMM / DTW
   ↓
Skor/probabilitas → ranking top-k → confidence
   ↓
Command mapper (threshold + label) → aksi editor
   ↓
Frontend mengeksekusi aksi
```

### 2.4 Model yang Dipilih dan Arsitekturnya

Sistem membandingkan enam pendekatan (plus majority-class baseline):

1. **SVM dengan kernel RBF** — classifier margin maksimum nonlinier pada fitur pooled 273 dimensi. Model `svm.joblib` dilatih pada subset 20.000 klip; `svm_full.joblib` dilatih pada seluruh data latih. Mendukung ekspor ONNX.
2. **Random Forest** — ensemble pohon keputusan; cepat dan memberikan probabilitas kelas langsung.
3. **k-NN** — distance-weighted neighbours pada fitur pooled; baseline nonparametrik.
4. **GMM-HMM** — 27 model HMM (5 state, 1 mixture, 5 iterasi, maksimal 300 sequence/kelas) untuk memodelkan urutan frame.
5. **DTW templates** — 190 template (49×39), nearest-template dynamic time warping.
6. **Majority class** — baseline trivial untuk membuktikan model belajar sesuatu.

Model final untuk aplikasi dipilih dengan dua kriteria yang terdokumentasi:

- **Akurasi per klip:** SVM (RBF) full unggul (81,55% test accuracy, 81,15% macro-F1).
- **Action firing dengan target false-trigger validasi:** Random Forest + softmax, threshold 0,26 dipilih pada notebook karena memiliki validation recall tertinggi di antara konfigurasi yang lolos latency budget 50 ms. Notebook mengekspor model ini sebagai `model.onnx`, dan `labels.json` saat ini mencatat threshold 0,26 serta `scores_are_probabilities: true`.

### 2.5 Local Inference

- Semua artefak model berada di `backend-python/ml_models/` dan dimuat *on demand* oleh `ModelRegistry`.
- Backend Python memakai `librosa` untuk ekstraksi fitur, `scikit-learn`/`joblib` untuk model pooled dan sequence, serta `onnxruntime` untuk model ONNX (dengan fallback `joblib` jika ONNX Runtime tidak tersedia).
- Tidak ada audio yang disimpan. Tidak ada request keluar untuk speech recognition.
- Pemanasan (`warm_up()` dan `get_runner()`) dilakukan sebelum WebSocket mengirim `ready`, sehingga biaya kompilasi numba/pemuatan model tidak masuk ke latency utterance pertama.

### 2.6 Algoritma yang Relevan

- **MFCC:** DCT dari log mel-spectrogram; merangkum envelope spektral.
- **Delta/delta-delta:** turunan temporal fitur; menangkap dinamika ucapan.
- **Pooling statistik:** mean, std, dan mean segmen temporal; mereduksi dimensi agar cocok untuk classifier tabular.
- **VAD berbasis energi:** RMS per frame 10 ms dalam dBFS, noise floor diperbarui hanya pada frame tenang (fall rate 0,10; rise rate 0,01), ambang mulai = noise + 12 dB, ambang akhir = noise + 6 dB, minimum −45 dBFS.
- **Softmax calibration:** `softmax(skor × skala)` untuk model yang mengeluarkan skor mentah; model probabilitas (RF/k-NN) memakai probabilitas langsung. Notebook juga mengevaluasi kalibrasi logistic regression.
- **Threshold operating point:** threshold dicari dari data validasi pada target false-trigger tertentu, lalu dievaluasi pada test.
- **Command mapping:** urutan keputusan `no_action_word` → `unknown_label` → `below_threshold` → `mapped`.

### 2.7 Model Limitations

- Fitur pooled membuang detail temporal halus, sehingga pasangan fonetik dekat (`no`/`go`, `forward`/`four`, `two`/`go`) mudah tertukar.
- `unknown` adalah kelas tersulit (F1 sekitar 0,55 pada SVM full).
- VAD energi sensitif terhadap noise non-stasioner, musik, suara lain, dan perbedaan gain mikrofon.
- Feature extraction tidak inkremental; fitur dihitung ulang per segmen yang sudah ditutup.
- Threshold dikalibrasi dari Speech Commands, belum dari mikrofon nyata.
- Tidak ada model bahasa atau konteks kalimat; setiap segmen diklasifikasi terisolasi.

---

## 3. System Design

### 3.1 System Architecture

```mermaid
flowchart LR
    U[User] -->|speak| M[Mikrofon]
    M --> B[Browser: Next.js + Monaco Editor]
    B -->|AudioWorklet 2048 frame, resample 16 kHz, PCM16LE| WS[WebSocket /api/voice/stream?model=...]
    WS --> P[Backend Python FastAPI]
    subgraph PY [backend-python]
        VAD[Energy VAD + segment buffer] --> FE[Feature extraction: word centering, MFCC 13, delta, delta-delta, pooling 273]
        FE --> MR[Model registry]
        MR --> SVM[SVM RBF / ONNX]
        MR --> RF[Random Forest]
        MR --> KNN[k-NN]
        MR --> GMM[GMM-HMM]
        MR --> DTW[DTW templates]
        SVM --> MAP[Command mapper]
        RF --> MAP
        KNN --> MAP
        GMM --> MAP
        DTW --> MAP
    end
    MAP -->|JSON result: label, confidence, top_k, latency, action| B
    B -->|onAction| E[Editor action handler: run, stop, scroll, tab, undo/redo, theme]
    B -->|/api/run + /ws terminal| G[Backend Go + Docker sandbox]
    subgraph GO [backend-go]
        EX[Execution engine & terminal]
        STUB[Legacy Go voice stub 78-dim / 37-class]
    end
    B -.->|optional demo| STUB
```

Komponen utama:

| Layer | Teknologi | Peran |
| --- | --- | --- |
| Frontend | Next.js 16 App Router, React 19, TypeScript, Tailwind, Monaco Editor | Editor, panel suara, capture mikrofon, eksekusi aksi |
| Voice backend | Python 3.12, FastAPI, Uvicorn, librosa, scikit-learn, ONNX Runtime, hmmlearn | Streaming VAD, fitur, inference 5 model, command mapping |
| Execution backend | Go 1.25, Fiber, WebSocket | Code runner `/api/run`, terminal web, stub suara legacy |
| Orkestrasi | Docker Compose | Menjalankan kedua backend; frontend berjalan lokal dengan npm |
| Artefak | Git LFS | Model `.joblib`, `.onnx`, `.npz`, notebook eksperimen |

### 3.2 Data Flow

1. Pengguna memilih model di panel Voice Models lalu menekan tombol mikrofon.
2. Browser meminta izin mikrofon, membuat `AudioContext`, dan memasang `AudioWorklet` (fallback `ScriptProcessorNode`) yang mengumpulkan 2048 sampel.
3. Setiap chunk di-resample ke 16 kHz, dikonversi ke PCM16LE, lalu dikirim sebagai binary WebSocket.
4. Backend menyambungkan byte sisa, memecah menjadi frame 10 ms, dan menjalankan `EnergyVAD`.
5. Saat speech dimulai, backend mengirim `{"type":"speech_start"}`. Saat segmen selesai (hangover 300 ms, durasi maksimum 2 s, atau pesan `{"type":"flush"}`), audio segmen dipotong dan diklasifikasi.
6. Feature extraction dilakukan di thread terpisah (`asyncio.to_thread`); inferensi diserialisasi dengan lock antar-request.
7. Backend mengirim `{"type":"result", ...}` berisi model, classifier, label, confidence, top-k, `inference_ms`, `feature_ms`, `e2e_ms`, `threshold`, `reason`, dan `action`.
8. Frontend menampilkan hasil dan memanggil `handleVoiceAction`. Jika aksi tidak dikenali/tidak diimplementasikan, UI menampilkannya sebagai “not wired in this build”.

### 3.3 Audio Streaming

- Format wire: **signed 16-bit little-endian mono PCM, 16 kHz**.
- Browser: `AudioWorklet` in-line (`AmbatuCodePcmCapture`) mengirim blok 2048 frame; resampling rata-rata sederhana ke 16 kHz; gain node 0 mencegah gema ke speaker.
- Pesan kontrol: `{"type":"flush"}` saat tombol mikrofon dilepas.
- Backend: `LiveRecognizer` menyimpan `pending` sampel, `byte_carry` untuk byte ganjil, dan `history` frame untuk pre-roll 100 ms.
- Go legacy socket `/ws/voice` memakai protokol lama (78-dimensi, 37 kelas) dan hanya untuk stub demo.

### 3.4 Preprocessing dan VAD

Parameter VAD ada di `backend-python/services/audio_stream.py` dan `backend-go/voice/params.go` (identik):

| Parameter | Nilai | Fungsi |
| --- | --- | --- |
| Frame | 10 ms (160 sampel) | Unit keputusan VAD |
| Frame level | mean-removed RMS dBFS | Energi |
| Initial noise floor | −60 dBFS | Estimasi awal |
| Start margin / end margin | +12 dB / +6 dB | Hysteresis |
| Minimum level | −45 dBFS | Tidak ada speech di bawah ini |
| Start frames | 3 | Konfirmasi onset |
| Hangover | 30 frame = 300 ms | Penutup utterance |
| Minimum speech | 10 frame = 100 ms | Membuang klik/batuk |
| Max utterance | 200 frame = 2 s | Memaksa segmen selesai |
| Pre-roll / tail | 100 ms / 100 ms | Konteks fitur |
| Disarm | 300 ms tenang | Mencegah retrigger noise konstan |

Setelah segmen ditutup, audio dipotong menjadi klip 1 detik yang berpusat pada segmen (`prepare_clip` → `_fit_to_clip` → `center_word`). Klip diproses dengan convolusi 3-frame dan threshold RMS untuk menemukan rentang ucapan, lalu digeser melingkar (`np.roll`) hingga pusat ucapan berada di sampel 8.000.

### 3.5 Local ASR Model dan Artefak

Direktori `backend-python/ml_models/`:

| File | Isi |
| --- | --- |
| `svm.joblib` | SVM RBF pada 20k klip latih |
| `svm_full.joblib` | SVM RBF pada seluruh data latih |
| `model.onnx` | Model ONNX hasil ekspor notebook (saat ini Random Forest + scaler; lihat catatan §4.7) |
| `random_forest.joblib` | Random Forest pooled |
| `knn.joblib` | k-NN pooled |
| `gmm_hmm.joblib` | 27 GMM-HMM |
| `dtw_templates.npz` | Template DTW |
| `scaler.joblib` | StandardScaler pooled |
| `seq_norm.npz` | Mean/std normalisasi sequence |
| `labels.json` | Urutan 27 kelas, silence/unknown id, threshold, decision rule, operating points |
| `feature_config.json` | Kontrak fitur lengkap + scaler/seq stats |
| `calibrators.joblib` | Kalibrator logistic regression per model |
| `model_comparison.csv` | Hasil evaluasi 7 model/baseline |
| `calibration_all_models.csv` | Threshold & operating point per model/metode |
| `wer_clip.csv` | WER klip + rincian S/D/I |
| `wer_stream.csv` | WER streaming per noise/model/metode |
| `golden_vectors.npz`, `golden_outputs.json` | Bukti vektor fitur/output untuk validasi parity |
| `speechrecognition-finalproject.ipynb` | Notebook training, evaluasi, kalibrasi, WER, streaming, ekspor |

### 3.6 Inference Pipeline

`ModelRegistry.predict(model_id, samples)`:

1. `prepare_clip(samples)` → klip 1 detik terpusat.
2. `extract_features(prepared)` → `(sequence 98×39, pooled 273)`.
3. Runner sesuai model:
   - `svm`: coba `ort.InferenceSession(model.onnx)`; jika gagal, `svm.joblib` + `scaler.joblib`.
   - `random_forest`, `knn`: `predict_proba(scaler.transform(pooled))`.
   - `gmm_hmm`: sequence step 2 dinormalisasi, `score()` tiap HMM, softmax dengan suhu 25.
   - `dtw`: sequence step 2 dinormalisasi, jarak DTW ke template, softmax negatif jarak.
4. Ambil top-5, bentuk `ClassifierOutput` (validasi: probabilitas [0,1], top-k terurut, top-k[0] sama dengan label/confidence).
5. `CommandMapper` membaca `command_map.json`, memeriksa label `no_action`, threshold, lalu mengembalikan `action` atau `null` beserta `reason`.
6. Waktu `feature_ms`, `inference_ms`, dan `e2e_ms` dikembalikan ke frontend.

### 3.7 Real-Time Transcription / Recognition

Sistem memenuhi alur streaming berikut:

```
User starts speaking
  → audio stream captured continuously
  → continuous frame-level VAD processing
  → speech_start event
  → utterance segment closed by VAD
  → local inference
  → result + editor action
  → user continues speaking (next segment)
```

Namun perlu dibedakan dari definisi tugas:

- **Tidak ada partial/intermediate transcription** yang diperbarui kata-per-kata selama pengguna masih berbicara. Hasil baru dikirim setelah segmen ditutup VAD (300 ms hangover), durasi maksimum tercapai (2 s), atau pengguna menekan stop (`flush`).
- **Output bukan teks kalimat**, melainkan label perintah + aksi editor.
- **Latency** yang diukur: (a) latency model per klip (fitur + inference = 10–37 ms), (b) latency streaming dari akhir speech VAD ke hasil (median 316–352 ms, p95 437–451 ms pada simulasi dengan hangover 200 ms + chunk 250 ms), (c) latency aktual aplikasi = VAD hangover 300 ms + chunk audio + queue + feature/inference. Model run dalam orde milidetik, sehingga komponen dominan latency adalah VAD hangover dan ukuran chunk, bukan inference.

Karena itu, secara jujur laporan ini menempatkan AmbatuCode sebagai **real-time limited-vocabulary command recognizer**, bukan continuous ASR yang menghasilkan partial transcript. Gap ini dibahas pada §7.7 dan menjadi batas kesesuaian terhadap definisi real-time pada brief tugas.

### 3.8 Application Interface

Panel Voice Models di frontend (`frontend/src/components/editor/VoicePanel.tsx`):

- Indikator koneksi (`Online` / `Connecting` / `Offline`).
- Pemilih model: 5 model terlatih + `Stub demo (Go)`; model yang dipilih membuka WebSocket `?model=<id>`.
- Kartu model: nama classifier, deskripsi, badge Best/Experimental, metrik test accuracy, macro-F1, inference ms, size MB, feature dim, jumlah kelas, threshold.
- Tombol mikrofon besar: mulai/berhenti mendengarkan; status `Listening — tap to stop`, `Recognizing…`, pesan error izin mikrofon.
- Hasil live/file: label besar, confidence, aksi yang dipetakan, alasan (`Action mapped`, `Below threshold`, `Recognised, but this word has no editor action`, dll.), daftar top-5 dengan bar probabilitas, serta `feature_ms`, `inference_ms`, `e2e_ms`.
- **Voice command guide**: daftar perintah yang terhubung ke UI; daftar `Recognized, no effect in this build` (`yes`, `no`, `on`, `off`, `learn`, `follow`); label yang diabaikan (`silence`, `unknown`).
- **Test a WAV clip**: unggah klip 1 detik untuk menjalankan model terpilih via REST.

Aksi editor yang benar-benar dieksekusi di `frontend/src/app/page.tsx`:

| Kata | Aksi | Efek UI |
| --- | --- | --- |
| `go` | `execute_active_file` | Menjalankan file aktif (Run) |
| `stop` | `stop_execution` | Menulis `^C` ke terminal |
| `up` / `down` | `scroll` | Scroll editor ±240 px |
| `left` / `right` | `switch_tab` | Berpindah tab sebelumnya/berikutnya |
| `zero`–`nine` | `select_tab_0..9` | Memilih tab berdasarkan indeks |
| `backward` / `forward` | `undo` / `redo` | Trigger undo/redo Monaco |
| `visual` | `toggle_theme` | Ganti tema terang/gelap |

---

## 4. Implementation

### 4.1 Development Environment

- **OS pengembangan:** Windows (Git Bash); container Linux untuk backend.
- **Frontend:** Node.js 20+, npm; Next.js 16.1.6, React 19.2.3, TypeScript 5, Tailwind CSS 3.4, Monaco Editor, xterm.js.
- **Backend Python:** Python 3.12 (image Docker), FastAPI 0.128.0, Uvicorn 0.40.0, Pydantic 2.12.5, NumPy 2.2.6, SciPy 1.15.2, scikit-learn 1.6.1, joblib 1.4.2, librosa 0.11.0, soundfile 0.14.0, onnxruntime 1.32.0, hmmlearn 0.3.3, numba 0.61.2.
- **Backend Go:** Go 1.25, Fiber v2, gorilla/websocket via Fiber websocket middleware.
- **Container:** `docker compose up --build` menjalankan `backend-python:8000` dan `backend-go:3002`; frontend dijalankan lokal `npm run dev` di port 3000.

### 4.2 Hardware

- Eksperimen notebook dijalankan pada **Kaggle CPU session, 4 core, tanpa GPU**; dataset diunduh dari TensorFlow Speech Commands v2.
- Aplikasi tidak membutuhkan GPU. Model dimuat di CPU; model besar (SVM full ~130 MB, RF ~60–200 MB) membutuhkan RAM dan waktu muat awal, tetapi setelah dimuat inference berjalan dalam milidetik.
- `<isi spesifikasi laptop/hardware pengujian aplikasi jika berbeda>`

### 4.3 Software dan Frameworks

Rincian dependensi ada di `backend-python/requirements.txt`, `backend-go/go.mod`, dan `frontend/package.json`. Ringkasnya:

- **Ekstraksi fitur:** librosa (melspectrogram, power_to_db, mfcc, delta), NumPy, SciPy.
- **Model:** scikit-learn (SVC, RandomForestClassifier, KNeighborsClassifier, StandardScaler), hmmlearn (GMMHMM), DTW implementasi NumPy di `model_registry.py`.
- **Deployment model:** joblib dan ONNX Runtime; ekspor ONNX memakai `skl2onnx` di notebook.
- **Komunikasi:** WebSocket FastAPI/Fiber, REST `/api/models`, `/api/models/predict`, `/health`.
- **Editor:** Monaco Editor, xterm.js, Socket.IO/WebSocket terminal.

### 4.4 Model Training (Ringkasan Notebook)

Notebook `backend-python/ml_models/speechrecognition-finalproject.ipynb` mencakup:

1. **Setup:** seed 42, profil training `light`, 4 core CPU.
2. **Dataset:** Google Speech Commands v2 (`speech_commands_v0.02`), 35 folder kata, 105.829 klip, 2.618 speaker; split resmi `validation_list.txt` dan `testing_list.txt`.
3. **Konstruksi kelas:** 25 kata perintah; 10 kata lain (`bed`, `bird`, `cat`, `dog`, `happy`, `house`, `marvin`, `sheila`, `tree`, `wow`) menjadi `unknown`; `silence` sintetis dari `_background_noise_` (5 file) dengan crop 1 detik, volume acak, dan pembagian waktu 80%/10%/10% untuk train/val/test agar tidak ada segmen noise yang sama.
4. **Total data final:** 92.255 klip — train 73.848, val 8.688, test 9.719. Distribusi kelas tidak seimbang (rasio maks/min 2,60; kelas terbesar `five` 4.052 klip, terkecil `forward` 1.557).
5. **Feature extraction:** seperti §2.2; sanity check pooled dimension 273.
6. **Standarisasi:** `StandardScaler` untuk pooled; mean/std per-kanal untuk sequence; frame step 2 untuk GMM-HMM/DTW.
7. **Model:** Majority, DTW (190 template), GMM-HMM (27 HMM × 5 state, 1 mix, 5 iter), SVM (grid C ∈ {1,3,10}? hasil terbaik C=3, gamma=scale), SVM full, Random Forest, k-NN (k=35 dari sweep 1–75).
8. **Evaluasi:** validation macro-F1 untuk pemilihan model dalam latency budget 50 ms; test accuracy, macro-F1, weighted-F1, per-class F1, confusion matrix, latency median/p95.
9. **Kalibrasi:** softmax vs logistic regression; threshold dari validasi pada target false-trigger 1%/2%/5%/10%; logistic memakai out-of-fold dengan `StratifiedGroupKFold` berdasarkan speaker.
10. **WER klip dan streaming:** definisi S/D/I, simulasi streaming 40 kata (30 command + 10 unknown) pada noise −50 dan −40 dBFS.
11. **Ekspor:** `model.onnx`, `labels.json`, `feature_config.json`, `golden_vectors.npz`, `golden_outputs.json`.

### 4.5 Application Implementation

| File | Implementasi |
| --- | --- |
| `backend-python/main.py` | Aplikasi FastAPI, CORS, router models, `/health` |
| `backend-python/routers/models.py` | `GET /api/models`, `POST /api/models/predict`, WebSocket `/api/voice/stream` (alias `/ws/models/live`) |
| `backend-python/services/features.py` | Kontrak fitur: decode PCM, resample WAV, word centering, MFCC+delta, pooling 273 |
| `backend-python/services/audio_stream.py` | `EnergyVAD` dan `LiveRecognizer` (streaming PCM → segmen → prediksi) |
| `backend-python/services/model_registry.py` | Pemuatan lazy 5 model, runner ONNX/joblib/sequence, softmax, mapping, katalog metrik |
| `backend-python/services/command_mapper.py` + `command_map.json` | Mapping label → aksi, threshold, reason |
| `frontend/src/components/editor/VoicePanel.tsx` | Capture mikrofon AudioWorklet/resample/PCM16, WebSocket, UI hasil, upload WAV |
| `frontend/src/lib/voiceModels.ts` | Tipe data, URL API/WS, fallback katalog, `fetchVoiceModels`, `predictWav` |
| `frontend/src/lib/voiceCommandGuide.ts` | Daftar perintah yang wired dan tidak wired |
| `frontend/src/app/page.tsx` | `handleVoiceAction`: eksekusi aksi editor |
| `backend-go/voice/` | VAD, MFCC 78-dim, stub classifier, streamer, mapper legacy |
| `backend-go/handlers/voice.go` | WebSocket `/ws/voice` legacy |
| `backend-go/main.go` | Route `/health`, `/api/run`, `/ws` terminal, `/ws/voice` stub |

### 4.6 Technical Decisions

1. **Klasik, bukan deep learning:** sesuai batasan tugas, memilih MFCC + classifier klasik yang ringan, deterministik, dan dapat dijelaskan.
2. **Python sebagai speech backend:** perbedaan kontrak lama Go (78-dim/37 kelas) dengan artefak terlatih (273-dim/27 kelas) dihindari dengan menjalankan fitur dan model di Python, sementara Go tetap untuk eksekusi kode.
3. **Streaming WebSocket + VAD:** audio diproses kontinu per 10 ms; inferensi hanya dilakukan saat segmen ucapan ditutup, sehingga hemat komputasi.
4. **Single source of truth command map:** `command_map.json` dipakai Python dan Go.
5. **Label dan confidence eksplisit:** respons selalu membawa `reason` dan `action: null` jika tidak dieksekusi, sehingga UI dapat menjelaskan mengapa tidak ada aksi.
6. **Threshold dapat di-override:** default dari `labels.json` (saat ini 0,26); env `AMBATUCODE_CONFIDENCE_THRESHOLD` dapat menurunkan/menaikkan threshold untuk demo atau evaluasi ketat.
7. **Model lazy load + warm-up:** mempercepat request pertama dan mengurangi waktu tunggu pengguna.
8. **Docker Compose:** memisahkan dependensi Go (toolchain sandbox) dan Python (numerical stack).

### 4.7 Catatan Integrasi Artefak Terbaru

Notebook terbaru mengekspor **Random Forest + softmax threshold 0,26** sebagai `model.onnx` dan memperbarui `labels.json` (`confidence_threshold: 0.26`, `score_scale: null`, `scores_are_probabilities: true`). Namun runtime saat ini masih memiliki beberapa ketidakselarasan yang perlu diselesaikan sebelum demo/evaluasi final:

- `backend-python/services/model_registry.py` masih memberi nama runner ONNX `SVM (RBF, ONNX)`, membaca output #2 sebagai skor SVM, dan melakukan `float(label_config.get("score_scale", 0.6309...))`. Dengan `score_scale: null`, pemuatan registry dapat gagal; selain itu semantik output ONNX Random Forest (probabilitas) berbeda dari SVM (decision scores).
- `frontend/src/lib/voiceModels.ts` masih menandai SVM sebagai `recommended` dan memakai threshold fallback 0,525; metadata ini belum mengikuti keputusan notebook terbaru.
- Katalog model di `ModelRegistry._MODEL_META` belum memuat `svm_full` sebagai pilihan UI, walaupun artefaknya sudah ada.
- Metrik di katalog dibaca dari `ml/reports/model_comparison.csv`, sedangkan folder `ml/` sudah tidak ada pada working tree; saat ini CSV berada di `backend-python/ml_models/`. Akibatnya metrik katalog bisa kosong dan frontend memakai fallback metadata lama.

Ini adalah pekerjaan integrasi, bukan kegagalan model; rekomendasi perbaikannya ada di §7.8.

---

## 5. Technical Experiment

### 5.1 Dataset / Audio Samples

- **Sumber:** Google Speech Commands v2 (Warden, 2018), 1 detik per klip, 16 kHz.
- **Kelas:** 27 kelas (25 perintah + `silence` + `unknown`).
- **Jumlah final:** 92.255 klip; train 73.848, val 8.688, test 9.719.
- **Speaker:** 2.618 speaker; median 30 klip/speaker.
- **Noise latar:** 5 file `_background_noise_`; untuk streaming, noise stasioner ditambahkan pada level −50 dBFS dan −40 dBFS.
- **Klip uji error contoh:** tiga klip dari `golden_outputs.json` (`backward/03401e93_nohash_0.wav`, `backward/03401e93_nohash_1.wav`, `backward/0c540988_nohash_0.wav`).

### 5.2 Experimental Design

| Kondisi | Deskripsi | Tujuan |
| --- | --- | --- |
| Baseline | Audio klip bersih, semua model pada split validasi/test resmi | Mengukur accuracy, macro-F1, WER, latency dasar |
| E1 — Background noise | Simulasi streaming dengan noise stasioner −50 dBFS dan −40 dBFS | Menguji robustness terhadap noise |
| E2 — Model comparison | SVM (20k), SVM full, RF, k-NN, GMM-HMM, DTW, majority | Membandingkan pendekatan klasik |
| E3 — Feature representation | Pooled 273 (SVM/RF/k-NN) vs sequence 49×39 (GMM-HMM/DTW) | Melihat pengaruh representasi fitur |
| E4 — Calibration / threshold | Softmax vs logistic regression; threshold untuk target false-trigger 1%, 2%, 5%, 10% | Mengukur trade-off recall vs false trigger |
| E5 — Streaming | Energy VAD + chunk 250 ms + segmen 1 detik berpusat | Mengukur detection rate, firing, latency streaming |

Kondisi yang secara langsung memengaruhi speech recognition adalah **E1 (noise)**; E2–E5 adalah variasi desain/metrik. Pengujian variasi speaker, aksen, kecepatan bicara, dan mikrofon berbeda belum dilakukan pada eksperimen teknis ini dan disarankan untuk pengujian lanjutan/user testing.

### 5.3 Evaluation Metrics

- **Accuracy:** proporsi prediksi benar pada test.
- **Macro-F1:** rata-rata F1 per kelas (adil untuk kelas tidak seimbang).
- **WER:** `(S + D + I) / N`. Pada klip: command salah = substitution; command ditolak/tidak keluar = deletion; silence/unknown yang memicu command = insertion; `N` = jumlah klip perintah di test (8.999). Pada streaming: edit distance antara urutan perintah referensi dan urutan perintah yang fired.
- **Latency:**
  - `feature_ms`: median waktu ekstraksi fitur (5,94 ms pada 100 klip test).
  - `infer_ms`: median waktu inferensi model per klip; p95 juga dilaporkan.
  - `e2e_ms`: `feature_ms + infer_ms`.
  - `streaming latency`: waktu dari akhir speech VAD ke hasil tersedia (termasuk hangover, chunk, processing).
- **Streaming metrics:** `cmd_segment_found`, `cmd_top1_correct`, `cmd_fired_correct`, `unknown_rejected`, `split_or_extra_segments`, `false_fires_outside_words`, `latency_median_ms`, `latency_p95_ms`, `processing_median_ms`.

### 5.4 Results — Model Comparison

Sumber: `backend-python/ml_models/model_comparison.csv`. Pemilihan model pada notebook memakai validation macro-F1 dengan latency budget 50 ms.

| Model | Input | Validation macro-F1 | Test accuracy | Test macro-F1 | Test weighted-F1 | Inference (ms) | p95 (ms) | E2E (ms) | Size (MB) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **SVM (RBF) full** | pool | **82,75%** | **81,55%** | **81,15%** | **81,62%** | 30,90 | 33,06 | 36,84 | 119,31 |
| SVM (RBF) | pool | 78,18% | 76,62% | 76,16% | 76,69% | 15,75 | 18,02 | 21,70 | 39,45 |
| Random Forest | pool | 74,68% | 72,64% | 71,54% | 72,19% | 4,43 | 6,77 | 10,37 | 202,80 |
| k-NN | pool | 70,77% | 69,79% | 68,03% | 69,29% | 25,09 | 26,14 | 31,03 | 81,23 |
| GMM-HMM | seq | 67,37% | 64,37% | 65,71% | 66,70% | 66,19 | 115,84 | 72,14 | 0,25 |
| DTW templates | seq | 17,31% | 15,30% | 15,71% | 16,88% | 8,35 | 8,95 | 14,30 | 1,45 |
| Majority class | pool | 0,31% | 4,30% | 0,31% | 0,35% | 0,045 | 0,063 | 5,99 | 0,001 |

Analisis singkat:

- SVM full memberi akurasi tertinggi, tetapi ukuran model besar dan latency e2e 36,84 ms (masih di bawah budget 50 ms).
- Random Forest jauh lebih cepat (e2e 10,37 ms) dengan akurasi 72,64%; keunggulannya muncul setelah threshold dikalibrasi pada target false-trigger.
- GMM-HMM lebih lambat (p95 115,84 ms) dan akurasinya lebih rendah; DTW templates tidak memadai pada konfigurasi ini (15,30%).
- Feature extraction (5,94 ms) menyumbang porsi besar dari e2e model cepat seperti Random Forest.

### 5.5 Results — Calibration dan Threshold

Sumber: `backend-python/ml_models/calibration_all_models.csv`. Label selalu argmax model; kalibrasi hanya mengubah confidence. Threshold dipilih dari validasi berdasarkan target false-trigger.

| Model | Metode | Threshold | Val recall | Test recall | Test wrong command | Test false trigger | E2E (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Majority class | softmax | 1,010 | 0,00% | 0,00% | 0,00% | 0,00% | 5,99 |
| Majority class | logistic | 0,046 | 0,00% | 0,00% | 0,00% | 0,00% | 5,99 |
| DTW templates | softmax | 0,143 | 9,90% | 7,78% | 9,70% | 5,28% | 14,30 |
| DTW templates | logistic | 0,122 | 13,30% | 11,32% | 5,68% | 4,86% | 14,30 |
| GMM-HMM | softmax | 0,791 | 23,66% | 21,48% | 3,07% | 4,72% | 72,14 |
| GMM-HMM | logistic | 0,669 | 34,97% | 34,71% | 0,78% | 3,06% | 72,14 |
| SVM (RBF) | softmax | 0,513 | 10,58% | 10,57% | 4,01% | 4,58% | 21,70 |
| SVM (RBF) | logistic | 0,695 | 41,36% | 37,38% | 2,36% | 4,17% | 21,70 |
| SVM (RBF) full | softmax | 0,586 | 17,06% | 16,31% | 4,07% | 4,44% | 36,84 |
| SVM (RBF) full | logistic | 0,696 | **51,36%** | **47,28%** | 3,30% | 6,81% | 36,84 |
| **Random Forest** | **softmax** | **0,260** | **59,21%** | **54,31%** | 3,88% | 5,69% | **10,37** |
| Random Forest | logistic | 0,723 | 57,36% | 53,05% | 3,26% | 4,03% | 10,37 |
| k-NN | softmax | 0,459 | 47,20% | 42,63% | 2,08% | 3,33% | 31,03 |
| k-NN | logistic | 0,603 | 45,08% | 40,59% | 2,03% | 4,03% | 31,03 |

**Keputusan notebook:** `BEST = Random Forest`, `METHOD = softmax`, `THRESHOLD = 0.26` berdasarkan validation recall tertinggi di antara kandidat yang memenuhi latency budget 50 ms.

Operating points Random Forest + softmax (test):

| Target false-trigger (val) | Threshold | Command recall | Wrong command | False trigger |
| ---: | ---: | ---: | ---: | ---: |
| 1% | 0,512 | 21,65% | 0,09% | 0,56% |
| 2% | 0,365 | 38,75% | 0,83% | 1,94% |
| 5% | 0,260 | 54,31% | 3,88% | 5,69% |
| 10% | 0,212 | 61,22% | 7,30% | 10,28% |

Interpretasi: akurasi top-1 per klip tidak sama dengan recall aksi. Threshold 0,26 menolak banyak ucapan benar (deletion) tetapi menekan false trigger. Trade-off ini harus dibaca bersama WER dan user testing.

### 5.6 Results — WER

#### 5.6.1 WER Klip (isolated clips)

Sumber: `backend-python/ml_models/wer_clip.csv`. `N = 8.999` klip perintah; baris `S/D/I` pada konfigurasi threshold.

| Model | WER command-only | WER argmax | WER softmax | S/D/I softmax | WER logistic | S/D/I logistic |
| --- | ---: | ---: | ---: | --- | ---: | --- |
| Majority class | 95,36% | 103,36% | 100,00% | 0/8.999/0 | 100,00% | 0/8.999/0 |
| DTW templates | 88,18% | 88,94% | 92,64% | 873/7.426/38 | 89,07% | 511/7.469/35 |
| GMM-HMM | 36,10% | 38,47% | 78,90% | 276/6.790/34 | 65,53% | 70/5.805/22 |
| SVM (RBF) | 23,19% | 25,24% | 89,80% | 361/7.687/33 | 62,95% | 212/5.423/30 |
| SVM (RBF) full | 18,27% | 19,92% | 84,04% | 366/7.165/32 | 53,26% | 297/4.447/49 |
| **Random Forest** | 26,61% | 29,55% | **46,15%** | 349/3.763/41 | **47,27%** | 293/3.932/29 |
| k-NN | 29,64% | 32,46% | 57,64% | 187/4.976/24 | 59,73% | 183/5.163/29 |

Catatan: `WER argmax` (tanpa threshold) untuk SVM full adalah yang terendah (19,92%), sesuai akurasi per klip. Setelah threshold diterapkan untuk menekan false trigger, WER naik karena deletion; Random Forest + softmax memberi WER threshold terendah (46,15%).

#### 5.6.2 WER Streaming

Sumber: `backend-python/ml_models/wer_stream.csv`. Stream berisi hingga 300 kata perintah dan 100 kata unknown; referensi = urutan kata yang diucapkan, hipotesis = urutan perintah yang fired; S/D/I dihitung dengan edit distance.

| Model | −50 dBFS softmax | −50 dBFS logistic | −40 dBFS softmax | −40 dBFS logistic |
| --- | ---: | ---: | ---: | ---: |
| Majority class | 100,00% | 100,00% | 100,00% | 100,00% |
| DTW templates | 89,00% | 86,67% | 92,00% | 90,00% |
| GMM-HMM | 76,67% | 65,33% | 81,00% | 68,33% |
| SVM (RBF) | 87,00% | 64,00% | 86,00% | 73,33% |
| SVM (RBF) full | 81,00% | 53,33% | 79,67% | 64,67% |
| **Random Forest** | **46,00%** | 48,00% | **59,33%** | 57,67% |
| k-NN | 56,67% | 58,67% | 65,67% | 64,67% |

Pada streaming, WER lebih tinggi daripada WER klip karena segmen dapat terpecah, ada noise, dan threshold menolak/memicu perintah. Random Forest tetap paling robust pada kedua level noise.

### 5.7 Results — Streaming Simulation (VAD + Model)

Sumber: output notebook §11, konfigurasi `BEST = Random Forest + softmax`, threshold 0,26, VAD hangover 200 ms, chunk 250 ms, 40 kata (30 command + 10 unknown) per skenario.

| Noise | Durasi stream | Segment ditemukan | Top-1 benar | Fired benar | Unknown ditolak | Segmen terpecah/tambahan | False fire di luar kata | Latency median | Latency p95 | Processing median |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| −50 dBFS | 71,5 s | 100,0% | 66,7% | 33,3% | 100,0% | 2 | 0 | 351,95 ms | 450,74 ms | 13,41 ms |
| −40 dBFS | 71,5 s | 93,3% | 53,3% | 36,7% | 100,0% | 1 | 0 | 315,99 ms | 437,25 ms | 10,27 ms |

Analisis:

- VAD menemukan hampir semua ucapan, dan unknown berhasil ditolak 100% pada simulasi ini.
- Namun `cmd_fired_correct` hanya 33–37%: threshold 0,26 menolak banyak prediksi benar, dan sebagian segmen top-1 salah.
- Tidak ada false fire di luar kata pada simulasi, tetapi jumlah kata uji kecil (40 kata) dan threshold perlu diuji pada mikrofon nyata.
- Latency dominan berasal dari VAD hangover + penantian chunk 250 ms; processing model hanya 10–13 ms.
- Latency aktual aplikasi memakai hangover 300 ms (lebih panjang 100 ms dari simulasi) sehingga perkiraan latency aplikasi ≈ simulasi + 100 ms (sekitar 420–550 ms), ditambah latency jaringan lokal.

### 5.8 Error Analysis

#### Contoh kesalahan terklasifikasi (SVM full, test)

Dari confusion matrix notebook (true → predicted : jumlah):

| True | Predicted | Jumlah | Tipe error | Pola |
| --- | --- | ---: | --- | --- |
| `no` | `go` | 44 | Substitution | Pasangan fonetik dekat /satu suku kata |
| `go` | `no` | 35 | Substitution | Pasangan fonetik dekat |
| `forward` | `four` | 27 | Substitution | Kata dasar/awalan sama |
| `two` | `go` | 24 | Substitution | Vokal akhir mirip |
| `go` | `down` | 23 | Substitution | — |
| `no` | `down` | 21 | Substitution | — |
| `down` | `nine` | 20 | Substitution | — |
| `down` | `no` | 20 | Substitution | — |
| `nine` | `unknown` | 20 | Substitution ke unknown | Digit terdeteksi OOV |
| `off` | `up` | 20 | Substitution | — |

Kelas dengan F1 terendah pada SVM full: `unknown` 0,549; `learn` 0,682; `go` 0,710; `forward` 0,711; `no` 0,711; `down` 0,741.

#### Contoh kesalahan pada klip nyata (`golden_outputs.json`)

| File | True label | System output | Confidence | Error type |
| --- | --- | --- | ---: | --- |
| `backward/03401e93_nohash_0.wav` | backward | yes | 0,2184 | Substitution |
| `backward/03401e93_nohash_1.wav` | backward | left | 0,1441 | Substitution |
| `backward/0c540988_nohash_0.wav` | backward | no | 0,2734 | Substitution |

Semua contoh di atas memiliki confidence rendah (< threshold 0,26–0,5), sehingga sistem menolak menjalankannya sebagai aksi—lebih aman daripada salah aksi, tetapi berarti perintah terlewat (deletion pada tingkat aplikasi).

#### Pola error berdasarkan jenis

| Reference | System Output | Error Type | Contoh nyata |
| --- | --- | --- | --- |
| `go` | `go` | Correct | Prediksi benar |
| `no` | `go` | Substitution | 44 kasus SVM full |
| `forward` | `four` | Substitution | 27 kasus SVM full |
| `silence` / `unknown` | `go` (di atas threshold) | Insertion | 41 insertion RF softmax pada klip test |
| Perintah apa pun dengan confidence < threshold | — (tidak ada output) | Deletion | 3.763 deletion RF softmax pada threshold 0,26 |
| `backward` | `yes` / `left` / `no` | Substitution (low confidence) | 3 klip golden |

**Pola utama:**

1. **Kesalahan fonetik pada kata pendek** (`no`/`go`, `two`/`go`, `down`/`no`/`nine`, `off`/`up`, `forward`/`four`).
2. **Rejection berlebihan** — deletion mendominasi error setelah threshold (3.763 dari 4.153 error RF softmax); recall aksi sekitar 54%.
3. **`unknown` dan kata teknis/ucapan pelan** sulit dibedakan dari perintah; kelas `unknown` F1 terendah (0,549).
4. **Noise dan segmentasi** — pada −40 dBFS, segment ditemukan turun ke 93,3% dan top-1 benar turun ke 53,3%; segmen dapat terpecah karena jeda internal kata.
5. **Tidak ada model bahasa/konteks** untuk mengoreksi kata yang mirip.

---

## 6. User Testing

> **Bagian ini sengaja belum diisi.** Penulis akan melakukan pengujian terhadap minimal 5 target user dan mengisi tabel serta analisis di bawah ini. Jangan memakai angka placeholder sebagai data.

### 6.1 Target Users

- Kelompok: `<isi, mis. mahasiswa tahun 1–2 Informatika yang memakai AmbatuCode saat mengerjakan tugas pemrograman>`
- Jumlah user: minimal 5.
- Karakteristik relevan: `<isi: pengalaman coding, jenis kelamin/usia bila relevan, kondisi mikrofon/laptop, kebutuhan aksesibilitas>`

### 6.2 Testing Scenario dan Tasks

Skenario: `<isi: sesi lab/ruang kelas, laptop dengan mikrofon internal, model yang dipilih, lingkungan noise>`

Contoh tugas realistis yang dapat dipakai:

1. Buka editor dan siapkan file kode sederhana; gunakan perintah suara untuk menjalankan file (`go`) dan menghentikan eksekusi (`stop`).
2. Gunakan perintah `up`/`down`, `left`/`right`, dan angka untuk bernavigasi di antara tab dan baris kode.
3. Gunakan `backward`/`forward` untuk undo/redo dan `visual` untuk mengganti tema.
4. Ucapkan sebuah perintah yang tidak ada di daftar/`unknown` untuk memeriksa apakah aplikasi menolaknya dengan aman.
5. Amati hasil transkripsi/aksi dan catat latency yang terlihat.

### 6.3 Testing Procedure

1. Jelaskan tujuan aplikasi dan daftar perintah singkat kepada user.
2. Berikan tugas satu per satu; amati apakah user memahami cara memakai mikrofon, model, dan umpan balik UI.
3. Catat masalah yang muncul (izin mikrofon, koneksi, salah aksi, perintah terlewat, kebingungan UI, latency).
4. Kumpulkan feedback melalui kuesioner/rating scale dan/atau wawancara singkat.
5. Dokumentasikan catatan observasi dan kutipan feedback.

### 6.4 Questionnaire / Rating Scale

Gunakan skala 1–5 untuk dimensi minimal berikut: **Ease of Use**, **Responsiveness**, **Transcription/Recognition Quality**, **Overall Satisfaction**. Tambahkan pertanyaan terbuka: masalah terbesar, fitur yang paling berguna, dan perbaikan yang diinginkan.

### 6.5 User Evaluation Results (Template — isi setelah pengujian)

| User | Ease of Use | Responsiveness | Recognition Quality | Overall Satisfaction | Catatan observasi |
| --- | ---: | ---: | ---: | ---: | --- |
| U1 | /5 | /5 | /5 | /5 | |
| U2 | /5 | /5 | /5 | /5 | |
| U3 | /5 | /5 | /5 | /5 | |
| U4 | /5 | /5 | /5 | /5 | |
| U5 | /5 | /5 | /5 | /5 | |
| **Rata-rata** | | | | | |

### 6.6 User Feedback Summary (Template)

- Masalah usability yang dilaporkan: `<isi>`
- Masalah recognition yang dilaporkan: `<isi>`
- Masalah latency yang dilaporkan: `<isi>`
- Interaksi yang membingungkan: `<isi>`
- Fitur yang berguna: `<isi>`
- Fitur yang hilang: `<isi>`
- Kepuasan keseluruhan: `<isi>`

### 6.7 Hubungkan Feedback dengan Evaluasi Sistem (Template)

| Feedback user | Hasil evaluasi teknis terkait | Interpretasi |
| --- | --- | --- |
| `<isi>` | `<isi, mis. WER/recall/threshold pada §5>` | `<isi>` |

---

## 7. Discussion

### 7.1 System Strengths

1. **Lokal penuh dan sesuai batasan:** semua speech inference berjalan di Python lokal dengan artefak di repository; tidak ada cloud speech API/LLM.
2. **Pipeline lengkap dan terukur:** audio capture → WebSocket → VAD → fitur → classifier → command mapping → aksi editor, dengan metrik feature/inference/e2e/latency streaming.
3. **Beberapa model klasik dapat dipilih** dari UI; perbandingan model, kalibrasi, WER, dan error analysis terdokumentasi.
4. **Ringan secara komputasi:** feature extraction sekitar 5,94 ms dan inference model 4–31 ms pada CPU; model cepat seperti Random Forest e2e sekitar 10,4 ms.
5. **Kontrol false trigger:** kelas `silence`/`unknown`, threshold, dan `reason` di UI mencegah aksi saat keyakinan rendah.
6. **Transport streaming nyata:** AudioWorklet + resample 16 kHz + PCM16LE + WebSocket, bukan upload file setelah selesai.

### 7.2 System Weaknesses

1. **Bukan continuous partial transcription:** hasil dikirim setelah segmen VAD ditutup, bukan diperbarui saat pengguna masih berbicara. Definisi real-time pada brief tugas menekankan partial/updated transcription saat speech berlangsung; AmbatuCode memenuhi streaming command recognition tetapi belum memenuhi partial transcription kata-per-kata.
2. **Recall aksi masih rendah:** pada threshold 0,26, test command recall 54,3% dan fired-correct streaming hanya 33–37%; banyak perintah benar ditolak.
3. **Kosakata terbatas dan tanpa konteks:** hanya 25 perintah; pasangan fonetik dekat sering tertukar; `unknown` F1 rendah.
4. **VAD energi rentan noise:** noise non-stasioner, suara lain, dan gain mikrofon berbeda dapat memicu/menghilangkan segmen.
5. **Model besar:** SVM full 119–130 MB, Random Forest 60–203 MB; waktu muat awal dan RAM tidak trivial.
6. **Threshold dan metrik berasal dari dataset publik**, belum divalidasi pada mikrofon dan ruangan nyata.
7. **Beberapa aksi dikenali tetapi tidak wired** (`yes`, `no`, `on`, `off`, `learn`, `follow`), dan UI menampilkan “not wired in this build”.
8. **Ketidakselarasan artefak terbaru** (lihat §4.7): `model.onnx` terbaru adalah Random Forest, `labels.json` memiliki `score_scale: null`, sedangkan registry masih mengasumsikan runner SVM dan membaca `score_scale` numerik; metadata frontend masih menandai SVM sebagai recommended.

### 7.3 Recognition Errors

Error didominasi oleh:

- **Substitusi fonetis** pada kata satu suku kata (`no`/`go`, `two`/`go`, `down`/`nine`/`no`, `off`/`up`, `forward`/`four`).
- **Deletion** akibat threshold dan rejection `unknown`/`silence` — penyumbang terbesar WER threshold.
- **Insertion** dari `silence`/`unknown` yang memicu perintah (relatif kecil: 41 insertion RF softmax pada klip test).
- **Kesalahan akibat noise dan segmentasi** pada streaming; top-1 turun dari 66,7% ke 53,3% saat noise naik dari −50 ke −40 dBFS.

### 7.4 Latency

- Inference model per klip: 4,4–66,2 ms median (mayoritas < 31 ms); feature extraction 5,94 ms.
- E2E per klip: 10,4–72,1 ms; SVM full 36,8 ms; Random Forest 10,4 ms.
- Streaming VAD-end ke hasil pada simulasi: median 316–352 ms, p95 437–451 ms; komponen dominan adalah VAD hangover + chunk penutup, bukan inference.
- Aplikasi aktual memakai hangover 300 ms dan chunk AudioWorklet; latency yang dirasakan pengguna kira-kira 0,4–0,6 detik ditambah jaringan lokal. Responsivitas ini cukup untuk perintah editor, tetapi tidak instan seperti partial transcription.

### 7.5 Usability

- UI menyediakan status koneksi, model, hasil top-k, alasan keputusan, dan latency, sehingga pengguna dapat memahami mengapa aksi berjalan atau tidak.
- Tombol mikrofon push-to-talk dan pesan error izin mikrofon jelas.
- Panduan perintah tersedia di panel.
- Kelemahan: pengguna harus mengucapkan kata perintah persis dari daftar; belum ada feedback visual level audio/level suara; aksi yang tidak wired dapat membingungkan; tombol stop mengirim `^C` ke terminal, bukan benar-benar mematikan proses secara paksa.

### 7.6 User Satisfaction

`<Diisi setelah Bagian 6: hubungkan skor kepuasan, keluhan utama, dan fitur favorit dengan hasil teknis §5.>`

### 7.7 Limitations

1. **Gap terhadap definisi real-time tugas:** belum ada partial/intermediate transcription selama speech berlangsung.
2. **Evaluasi teknis belum mencakup variasi speaker/aksen/mikrofon/kecepatan bicara secara sistematis**; baru noise dan model comparison.
3. **Evaluasi pengguna belum dilakukan** pada laporan ini.
4. **Threshold dan VAD belum dituning pada audio mikrofon nyata**.
5. **Asimetri artefak/runtime** di §4.7.
6. **Dataset tidak disertakan di repository**; notebook membutuhkan unduhan Speech Commands v2 (beberapa GB) atau mount Kaggle.
7. **Tidak ada pemrosesan bahasa alami**; perintah multi-kata di luar ruang lingkup.

### 7.8 Potential Improvements

1. **Selaraskan artefak dan runtime:** dukung `scores_are_probabilities`/`score_scale: null` di `ModelRegistry`, buat runner ONNX generik untuk Random Forest, tambahkan `svm_full` ke katalog, perbarui metadata fallback frontend.
2. **Tambahkan partial transcription/feedback streaming:** tampilkan label kandidat sementara selama segmen berlangsung (mis. sliding window/partial hypotheses) atau perluas ruang lingkup ke ASR kata-kata beruntun agar memenuhi definisi partial transcription.
3. **Tingkatkan recall aksi:** tuning threshold per model pada data mikrofon nyata; pertimbangkan confidence calibration logistic untuk SVM/RF; evaluasi operating point 5% false trigger.
4. **Perbaiki VAD dan segmentasi:** adaptive noise floor, merger segmen, atau neural VAD jika constraint deep learning dilonggarkan; tuning hangover/chunk.
5. **Perbaiki fitur/Model:** coba fitur sequence untuk SVM/RF atau model deep KWS ringan (BC-ResNet/MatchboxNet) hanya jika constraint no-deep-learning dicabut; augmentasi noise dan speaker.
6. **Wired semua aksi atau bersihkan command map** sesuai UI final; tambahkan umpan balik visual level mikrofon dan status proses.
7. **Perluas pengujian:** beberapa mikrofon, jarak, aksen, kecepatan bicara, dan ruangan; catat insertion/false fire dan missed command.
8. **Tambahkan skrip training/standalone** di luar notebook dan sertakan dataset loader yang reproducible.

---

## 8. Conclusion

### 8.1 Main Findings

- AmbatuCode berhasil membangun aplikasi editor kode dengan kontrol suara lokal berbasis KWS klasik: audio streaming 16 kHz PCM16 melalui WebSocket, energy VAD, fitur MFCC+delta 273 dimensi, lima model klasik, dan command mapping ke aksi editor.
- **SVM (RBF) full** adalah model paling akurat untuk klasifikasi klip: **81,55% test accuracy, 81,15% macro-F1, e2e 36,84 ms**.
- Untuk action firing dengan target false-trigger 5% pada validasi, **Random Forest + softmax threshold 0,26** dipilih: **54,31% test command recall, 3,88% wrong command, 5,69% false trigger, e2e 10,37 ms**, dan WER klip threshold terendah **46,15%**.
- Pada streaming noise −50/−40 dBFS, model yang sama menghasilkan WER **46,0%/59,3%**, unknown rejection 100%, latency VAD-end ke hasil **median 316–352 ms (p95 437–451 ms)** dengan processing model 10–13 ms.
- Error utama: substitusi fonetik (`no`/`go`, `forward`/`four`), deletion akibat threshold, dan penolakan `unknown`/`silence`; `unknown` adalah kelas tersulit.

### 8.2 Achievement of Project Objectives

| Objective | Status | Bukti |
| --- | --- | --- |
| Aplikasi menerima input mikrofon streaming lokal | Tercapai | AudioWorklet, WebSocket `/api/voice/stream`, `LiveRecognizer` |
| Pipeline speech recognition lokal tanpa cloud API | Tercapai | `features.py`, `model_registry.py`, artefak lokal, tes `test_no_llm.py` |
| Mengenali 25 perintah + menolak `silence`/`unknown` | Tercapai dengan catatan | 27 kelas; recall aksi masih 54% pada threshold terpilih |
| Mapping ke aksi editor nyata | Tercapai sebagian | 19 aksi di command map; 8 aksi wired di `page.tsx`; sisanya tidak wired |
| Perbandingan model + metrik kuantitatif & real-time | Tercapai | `model_comparison.csv`, `wer_clip.csv`, `wer_stream.csv`, tabel §5 |
| Error analysis | Tercapai | Confusion matrix, weak classes, golden outputs, contoh S/D/I |
| Evaluasi pengguna minimal 5 target user | **Belum** | Bagian 6 menunggu penulis |
| Kesesuaian penuh definisi partial transcription | **Belum tercapai** | Hasil per segmen setelah VAD, bukan partial kata-per-kata |

### 8.3 System Performance

Model terakurat mencapai 81,55% accuracy pada klip bersih, tetapi performa aksi end-to-end lebih rendah (recall 54,31%, WER 46,15%) karena threshold dan false-trigger control. Latency inference rendah (10–37 ms per klip); latency yang dirasakan pengguna didominasi VAD hangover dan chunk streaming (ratusan milidetik). Aplikasi stabil untuk demo perintah terbatas, tetapi belum siap untuk penggunaan produksi tanpa tuning threshold pada data nyata.

### 8.4 User Testing Findings

`<Diisi setelah Bagian 6: ringkasan temuan pengujian pengguna, masalah utama, dan kaitannya dengan temuan teknis.>`

### 8.5 Main Limitations

1. Belum ada partial transcription saat speech berlangsung.
2. Recall aksi dan WER threshold masih jauh dari ideal.
3. Threshold/VAD belum dituning pada mikrofon dan lingkungan nyata.
4. Evaluasi variasi speaker/aksen/mikrofon belum lengkap.
5. Artefak terbaru dan runtime belum sepenuhnya selaras (§4.7).

### 8.6 Future Improvements

Prioritas jangka pendek: selaraskan `model.onnx`/`labels.json` dengan `ModelRegistry`, perbarui metadata frontend, wired/bersihkan aksi editor, dan lakukan user testing 5 pengguna. Jangka menengah: tuning threshold/VAD pada data mikrofon nyata, tambahkan partial/streaming feedback, perluas evaluasi noise/speaker/mikrofon. Jangka panjang (jika constraint dilonggarkan): bandingkan dengan BC-ResNet/MatchboxNet pada split dan 27 kelas yang sama.

---

## 9. Required Evidence Checklist

| Bukti wajib | Lokasi / status |
| --- | --- |
| Screenshot aplikasi | `docs/assets/screenshot-voice-panel.png` — **belum ada; tambahkan screenshot panel suara + editor + hasil** |
| System architecture diagram | Diagram Mermaid §3.1 (render ke PNG bila diperlukan) |
| Experimental results | `backend-python/ml_models/model_comparison.csv`, `calibration_all_models.csv` |
| Transcription / prediction examples | `backend-python/ml_models/golden_outputs.json`, tabel §5.8 |
| WER / evaluation results | `backend-python/ml_models/wer_clip.csv`, `wer_stream.csv` |
| Latency measurement | Tabel §5.4, §5.7; `inference_ms`/`feature_ms`/`e2e_ms` di API; latency streaming di output notebook §11 |
| User testing results | **Bagian 6 — diisi penulis** |
| User feedback | **Bagian 6.4–6.6 — diisi penulis** |
| Analysis of feedback | **Bagian 6.7 dan §7.6 — diisi penulis** |
| Training/evaluation notebook | `backend-python/ml_models/speechrecognition-finalproject.ipynb` |
| Golden vectors feature contract | `backend-python/ml_models/golden_vectors.npz`, `golden_outputs.json`, `feature_config.json` |

---

## References

1. Warden, P. (2018). *Speech Commands: A Dataset for Limited-Vocabulary Speech Recognition*. arXiv:1804.03209.
2. Kim, B., Chang, S., Lee, J., & Sung, D. (2021). *Broadcasted Residual Learning for Efficient Keyword Spotting*. INTERSPEECH 2021. arXiv:2106.04140.
3. Majumdar, S., & Ginsburg, B. (2020). *MatchboxNet: 1D Time-Channel Separable Convolutional Neural Network Architecture for Speech Commands Recognition*. INTERSPEECH 2020. arXiv:2004.08531.
4. Radford, A., et al. (2022). *Robust Speech Recognition via Large-Scale Weak Supervision* (Whisper). arXiv:2212.04356.
5. Davis, S., & Mermelstein, P. (1980). *Comparison of Parametric Representations for Monosyllabic Word Recognition in Continuously Spoken Sentences*. IEEE Transactions on Acoustics, Speech, and Signal Processing.
6. ONNX Runtime. *Cross-platform machine-learning model accelerator*. https://onnxruntime.ai/docs/
7. Dokumentasi internal: `README.md`, `docs/ANALISIS_SOTA.md`, `backend-python/ml_models/feature_config.json`, `backend-python/ml_models/labels.json`, `backend-python/ml_models/speechrecognition-finalproject.ipynb`.
