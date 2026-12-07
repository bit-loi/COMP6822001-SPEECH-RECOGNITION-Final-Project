# Analisis State of the Art (SOTA) — AmbatuCode

## 1. Konteks Penilaian

AmbatuCode menyelesaikan tugas **keyword spotting (KWS) atau limited-vocabulary speech recognition** untuk mengendalikan editor kode. Input berupa kata terisolasi, sedangkan output berupa satu dari 27 kelas: 25 kata perintah, `silence`, dan `unknown`. Ini berbeda dari automatic speech recognition (ASR) umum yang mentranskripsikan kalimat bebas.

Project memiliki batasan desain berikut:

- speech recognition berjalan secara lokal;
- tidak menggunakan cloud speech API;
- tidak menggunakan deep learning pada speech path;
- model harus dapat dipakai dalam pipeline streaming dengan latency rendah;
- kelas `silence` dan `unknown` harus ditangani agar tidak semua audio memicu aksi.

Karena itu, istilah SOTA perlu dibedakan menjadi dua hal:

1. **SOTA penelitian untuk KWS/ASR secara umum**, yang saat ini banyak menggunakan deep neural network.
2. **Metode terbaik yang sesuai dengan constraint project**, yaitu pipeline klasik berbasis MFCC dan classifier non-deep-learning.

SVM-RBF adalah model terbaik dalam eksperimen internal AmbatuCode, tetapi **tidak tepat disebut sebagai SOTA umum** untuk speech recognition. Demikian pula, MFCC, GMM-HMM, DTW, Random Forest, dan k-NN lebih tepat diposisikan sebagai metode klasik atau baseline yang masih relevan.

## 2. Ringkasan Metode dan Keputusan Penggunaan

| Metode/teknologi | Relevansi | Status di AmbatuCode | Alasan utama |
| --- | --- | --- | --- |
| MFCC + delta + delta-delta | Representasi fitur klasik untuk KWS | **Dipakai**, tetapi kontrak runtime dan artefak belum sama | Ringan, interpretabel, sesuai constraint non-deep-learning |
| SVM dengan kernel RBF | Classifier klasik untuk fitur berdimensi tetap | **Dipakai pada artefak model, belum aktif di runtime** | Hasil terbaik pada perbandingan internal dan sudah diekspor ke ONNX |
| Random Forest, k-NN, GMM-HMM, DTW | Baseline klasik | **Dipakai untuk pembanding, bukan model utama** | Membantu membuktikan pilihan model berdasarkan evaluasi |
| BC-ResNet | Deep KWS efisien dengan hasil sangat tinggi pada Speech Commands | **Tidak dipakai** | Melanggar constraint no-deep-learning dan membutuhkan pipeline training/deployment neural network |
| MatchboxNet | Deep KWS berbasis time-channel separable convolution | **Tidak dipakai** | Alasan constraint yang sama; lebih relevan jika constraint diubah |
| Whisper | ASR general-purpose berbasis Transformer | **Tidak dipakai** | Tugasnya berbeda, lebih berat, dan berbasis deep learning |
| Neural VAD, misalnya Silero VAD | Deteksi ucapan berbasis model terlatih | **Tidak dipakai; VAD berbasis energi digunakan** | Energy VAD sederhana dan sesuai constraint; neural VAD dapat menjadi alternatif jika deep learning diizinkan |
| ONNX + ONNX Runtime | Standardisasi dan eksekusi inferensi lintas platform | **ONNX sudah dipakai; runtime belum terintegrasi** | Memungkinkan inferensi lokal tanpa cloud dan memisahkan model dari bahasa training |

## 3. Metode yang Dipakai dan Alasannya

### 3.1 MFCC, delta, dan delta-delta

MFCC merangkum karakteristik spektral suara dalam representasi yang jauh lebih kecil daripada audio mentah. Delta dan delta-delta menambahkan informasi perubahan fitur terhadap waktu. Pada artefak model AmbatuCode, 39 kanal tersebut dipooling menjadi 273 fitur melalui mean, standard deviation, dan mean dari lima segmen temporal.

Metode ini dapat dipakai karena:

- sesuai dengan batasan non-deep-learning;
- tidak memerlukan cloud API saat inference;
- memiliki biaya komputasi yang relatif kecil;
- cocok untuk kata terisolasi dengan kosakata terbatas;
- dapat diimplementasikan dan diuji parity-nya antara Python dan Go;
- cukup kuat sebagai baseline klasik ketika dikombinasikan dengan classifier seperti SVM-RBF.

Namun, MFCC bukan representasi yang dipelajari secara end-to-end. Informasi yang tidak tertangkap oleh koefisien dan pooling dapat hilang. Perbedaan kecil pada window, FFT, mel filter, delta, normalisasi, atau pooling juga dapat merusak kompatibilitas model. Masalah ini benar-benar terlihat di project: runtime Go masih menggunakan kontrak 78 dimensi, sedangkan model menggunakan 273 dimensi.

**Kesimpulan:** tetap layak digunakan untuk versi final yang mengikuti constraint klasik, tetapi implementasi runtime harus disamakan dengan `feature_config.json`.

### 3.2 SVM dengan kernel RBF

SVM-RBF digunakan sebagai model utama pada artefak karena memberikan hasil terbaik dalam evaluasi internal:

- validation macro-F1: **78,18%**;
- test accuracy: **76,62%**;
- test macro-F1: **76,16%**;
- model inference: sekitar **16,66 ms**;
- waktu feature + inference pada evaluasi: sekitar **23,17 ms**.

Alasan pemilihannya adalah:

- dapat membentuk decision boundary nonlinier pada fitur MFCC yang telah dipooling;
- sesuai untuk input berdimensi tetap dan klasifikasi multi-kelas;
- mengungguli Random Forest, k-NN, GMM-HMM, DTW, dan majority baseline pada validation macro-F1;
- sudah tersedia sebagai `svm.joblib` dan `model.onnx`;
- dapat dijalankan secara lokal tanpa layanan cloud.

Keterbatasannya adalah SVM bukan pendekatan SOTA modern untuk audio mentah dan performanya bergantung pada kualitas feature engineering. Pada project, F1 kelas `unknown` juga baru 45,10%, lebih rendah daripada sebagian besar kelas perintah. Ini menunjukkan rejection terhadap kata di luar kosakata masih perlu ditingkatkan.

**Kesimpulan:** SVM-RBF adalah pilihan paling rasional untuk melanjutkan project saat ini. Prioritasnya adalah integrasi dan perbaikan streaming, bukan mengganti model hanya karena ada arsitektur neural yang lebih baru.

### 3.3 Model klasik lain sebagai baseline

Random Forest, k-NN, GMM-HMM, dan DTW tetap memberikan kontribusi metodologis:

- **Random Forest** memberikan inference sekitar 5,08 ms dengan test accuracy 72,64%, sehingga menjadi alternatif ketika latency lebih penting daripada accuracy.
- **k-NN** memberikan baseline nonparametrik sederhana, tetapi inference dan ukuran model tidak lebih menarik daripada SVM.
- **GMM-HMM** memodelkan urutan frame secara eksplisit, tetapi lebih lambat dan menghasilkan macro-F1 lebih rendah pada eksperimen ini.
- **DTW** berguna sebagai baseline pencocokan template, tetapi test accuracy 15,30% menunjukkan bahwa pendekatan tersebut tidak memadai untuk konfigurasi project.
- **Majority class** membuktikan bahwa hasil model nyata jauh di atas prediksi trivial.

Model-model tersebut dipakai sebagai pembanding, bukan seluruhnya perlu di-deploy.

### 3.4 Energy-based VAD

VAD pada backend Go menggunakan RMS/dBFS, estimasi noise floor, margin berbeda untuk start/end, beberapa frame konfirmasi, hangover, pre-roll, dan tail. Pendekatan ini dapat dipakai karena ringan, deterministik, serta tidak membutuhkan model deep learning atau layanan eksternal.

Kekurangannya adalah sensitivitas terhadap noise nonstasioner, musik, suara lain, dan perbedaan gain mikrofon. Hasil streaming yang menunjukkan segmen terpecah/tambahan menegaskan bahwa segmentasi masih menjadi bagian yang perlu disetel.

**Kesimpulan:** energy VAD sesuai untuk versi klasik. Penggantian dengan neural VAD belum dibenarkan oleh constraint saat ini; tuning dan evaluasi noise harus didahulukan.

## 4. SOTA Modern yang Tidak Dipakai dan Alasannya

### 4.1 BC-ResNet

BC-ResNet menggunakan broadcasted residual learning dan kombinasi konvolusi temporal 1D serta frekuensi-temporal 2D untuk KWS yang efisien. Paper Kim et al. melaporkan top-1 accuracy 98,0% pada Speech Commands v1 dan 98,7% pada v2, dengan efisiensi parameter dan komputasi sebagai fokus utama.

BC-ResNet sangat relevan karena:

- dirancang khusus untuk keyword spotting;
- menggunakan dataset yang sama dalam keluarga benchmark;
- menargetkan perangkat dengan resource terbatas;
- menyediakan trade-off antara ukuran model dan accuracy melalui model scaling.

Namun, BC-ResNet **tidak dipakai** karena:

1. merupakan deep neural network, sehingga bertentangan dengan constraint speech path project;
2. memerlukan training pipeline, augmentasi, framework, dan validasi deployment yang berbeda;
3. accuracy paper tidak dapat langsung dibandingkan dengan 76,62% pada project karena jumlah kelas, split, perlakuan `unknown`/`silence`, dan protokol evaluasi tidak sama;
4. clip accuracy tinggi tidak otomatis menyelesaikan VAD, threshold, false activation, dan streaming latency di AmbatuCode.

Jika constraint deep learning dicabut, BC-ResNet merupakan kandidat kuat untuk diteliti ulang menggunakan **split dan 27 kelas yang sama**, lalu dibandingkan secara adil terhadap SVM-RBF.

### 4.2 MatchboxNet

MatchboxNet adalah arsitektur deep residual network dengan 1D time-channel separable convolution untuk speech command recognition. Model ini dirancang agar ringan, scalable, dan sesuai untuk perangkat dengan komputasi terbatas. Paper-nya juga membahas augmentasi noise untuk meningkatkan robustness.

MatchboxNet relevan sebagai referensi SOTA efisien, tetapi tidak dipakai karena alasan constraint deep learning dan kebutuhan infrastruktur training yang sama seperti BC-ResNet. Untuk project sekarang, menambahkan MatchboxNet akan memperluas pekerjaan tanpa menyelesaikan blocker utama, yaitu integrasi model yang sudah ada.

MatchboxNet baru layak dipertimbangkan apabila project diarahkan ulang ke neural KWS dan kebutuhan noise robustness menjadi prioritas.

### 4.3 Whisper dan ASR general-purpose

Whisper dilatih menggunakan 680.000 jam supervision multilingual dan multitask untuk robust speech recognition. Model ini relevan jika tujuan sistem adalah transkripsi bebas, multilingual ASR, atau voice typing.

Whisper tidak dipakai karena:

- output utama AmbatuCode adalah label perintah, bukan transkripsi kalimat;
- Whisper merupakan deep learning, sehingga tidak memenuhi constraint project;
- model dan compute-nya lebih besar daripada kebutuhan 27-class KWS;
- transkripsi bebas masih membutuhkan langkah tambahan untuk intent/keyword mapping dan rejection;
- penggunaan hosted Whisper API juga bertentangan dengan constraint no-cloud-speech-API;
- untuk kontrol editor, false transcription dapat langsung menjadi aksi yang salah sehingga tetap memerlukan validasi confidence dan keselamatan aksi.

Whisper baru masuk akal jika ruang lingkup diperluas menjadi dictation kode atau perintah bahasa alami. Untuk perintah kata tunggal, KWS khusus lebih langsung dan lebih efisien.

## 5. Teknologi Deployment: ONNX Runtime

ONNX bukan algoritma speech recognition dan bukan SOTA model, tetapi merupakan teknologi deployment yang relevan. SVM-RBF AmbatuCode sudah diekspor ke `model.onnx` dengan input 273 fitur dan scaler di dalam graph.

Penggunaan ONNX Runtime dapat memberikan:

- inferensi lokal tanpa cloud;
- pemisahan antara scikit-learn sebagai lingkungan training dan Go sebagai runtime aplikasi;
- format model yang portable;
- integrasi melalui binding Go atau Python sidecar.

Saat ini statusnya baru **siap dari sisi artefak**, belum dari sisi integrasi aplikasi. Decision rule juga harus mengikuti `labels.json`: label diambil dari argmax score output, sedangkan confidence dihitung menggunakan softmax score yang telah diskalakan. Membaca output ONNX tanpa mengikuti kontrak tersebut dapat menghasilkan keputusan yang salah.

## 6. Posisi AmbatuCode terhadap SOTA

Posisi yang paling akurat adalah:

- **Dari sisi riset umum:** AmbatuCode tidak menggunakan SOTA neural KWS/ASR karena constraint project secara eksplisit memilih pendekatan klasik.
- **Dari sisi eksperimen internal:** SVM-RBF merupakan model terbaik dari enam pendekatan yang dibandingkan.
- **Dari sisi rekayasa sistem:** project sudah mengadopsi praktik yang relevan, yaitu local inference, streaming WebSocket, VAD, feature-contract validation, model baseline comparison, confidence threshold, rejection, dan ekspor ONNX.
- **Dari sisi kesiapan produk:** model belum dapat disebut terintegrasi karena runtime masih memakai StubClassifier dan performa firing pada streaming evaluation masih rendah.

Angka BC-ResNet sebesar 98,7% dan SVM AmbatuCode sebesar 76,62% tidak boleh digunakan untuk menyimpulkan selisih kualitas secara langsung. Perbandingan yang sah membutuhkan vocabulary, split, pre-processing, metode pembentukan `unknown`/`silence`, dan metrik evaluasi yang setara.

## 7. Rekomendasi

Untuk final project saat ini, rekomendasi utamanya adalah **mempertahankan MFCC + SVM-RBF** karena sudah sesuai constraint dan memberikan hasil internal terbaik. Usaha berikutnya sebaiknya difokuskan pada:

1. menyamakan kontrak fitur 273 dimensi;
2. mengintegrasikan ONNX Runtime;
3. menerapkan label dan confidence decision rule dengan benar;
4. meningkatkan command recall serta menekan false trigger pada streaming;
5. menguji robustness pada beberapa pembicara dan kondisi noise;
6. menyediakan training script agar hasil dapat direproduksi.

BC-ResNet atau MatchboxNet dapat dijadikan pengembangan lanjutan jika aturan no-deep-learning dihapus. Whisper hanya relevan jika tujuan project berubah dari keyword spotting menjadi transkripsi ucapan bebas. Dengan demikian, keputusan tidak memakai SOTA neural bukan karena teknologinya tidak relevan, tetapi karena tugas, constraint, dan prioritas integrasi project berbeda.

## 8. Referensi

1. Warden, P. (2018). *Speech Commands: A Dataset for Limited-Vocabulary Speech Recognition*. [arXiv:1804.03209](https://arxiv.org/abs/1804.03209).
2. Kim, B., Chang, S., Lee, J., & Sung, D. (2021). *Broadcasted Residual Learning for Efficient Keyword Spotting*. INTERSPEECH 2021. [arXiv:2106.04140](https://arxiv.org/abs/2106.04140).
3. Majumdar, S., & Ginsburg, B. (2020). *MatchboxNet: 1D Time-Channel Separable Convolutional Neural Network Architecture for Speech Commands Recognition*. INTERSPEECH 2020. [arXiv:2004.08531](https://arxiv.org/abs/2004.08531).
4. Radford, A., et al. (2022). *Robust Speech Recognition via Large-Scale Weak Supervision* (Whisper). [arXiv:2212.04356](https://arxiv.org/abs/2212.04356).
5. ONNX Runtime. *Cross-platform machine-learning model accelerator*. [Dokumentasi resmi](https://onnxruntime.ai/docs/).
6. Dokumentasi internal: `ml/README.md`, `ml/model/feature_config.json`, `ml/model/labels.json`, dan seluruh laporan pada `ml/reports/`.
