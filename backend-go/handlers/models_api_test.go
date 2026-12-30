package handlers

// Cross-backend contract test: the Go engine and the Python model API must
// agree on the trained confidence threshold, and the Python serving endpoint
// must reproduce the golden outputs recorded by the training notebook.
//
// The test talks to a running Python backend on AMBATUCODE_MODEL_API_URL
// (default http://127.0.0.1:8000).  When no server is up it spawns one from
// backend-python/venv (or the python3/python on PATH) and kills it afterwards.
// It skips when neither a server nor a Python interpreter is available.

import (
	"archive/zip"
	"bytes"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"ambatucode-engine/voice"
)

const (
	trainedThreshold = 0.26 // ml_models/labels.json
	goldenTolerance  = 0.001
	defaultAPIURL    = "http://127.0.0.1:8000"
)

type modelCatalog struct {
	Models []struct {
		ID          string  `json:"id"`
		Threshold   float64 `json:"threshold"`
		Recommended bool    `json:"recommended"`
		Available   bool    `json:"available"`
		FeatureDim  int     `json:"feature_dim"`
	} `json:"models"`
	DefaultModel        string   `json:"default_model"`
	Labels              []string `json:"labels"`
	ConfidenceThreshold float64  `json:"confidence_threshold"`
	FeatureDim          int      `json:"feature_dim"`
}

type goldenTopK struct {
	Label      string  `json:"label"`
	Confidence float64 `json:"confidence"`
}

type goldenCase struct {
	File      string `json:"file"`
	TrueLabel string `json:"true_label"`
	Output    struct {
		Label      string       `json:"label"`
		Confidence float64      `json:"confidence"`
		TopK       []goldenTopK `json:"top_k"`
	} `json:"output"`
}

type npyArray struct {
	data  []float32
	shape []int
}

// Shared state for the Python backend spawned by modelAPI.
var (
	apiMu      sync.Mutex
	apiBaseURL string
	spawnedCmd *exec.Cmd
	spawnLog   bytes.Buffer
)

// repoRoot walks up from the test's working directory (backend-go/handlers)
// until it finds the deployed labels.json.
func repoRoot(t *testing.T) string {
	t.Helper()
	dir, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}
	for {
		candidate := filepath.Join(dir, "backend-python", "ml_models", "labels.json")
		if info, err := os.Stat(candidate); err == nil && !info.IsDir() {
			return dir
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			t.Fatal("repository root not found above " + dir)
		}
		dir = parent
	}
}

func apiReachable(base string) bool {
	client := &http.Client{Timeout: 2 * time.Second}
	resp, err := client.Get(base + "/api/models")
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	return resp.StatusCode == http.StatusOK
}

func getJSON(t *testing.T, url string, timeout time.Duration, dest any) error {
	t.Helper()
	client := &http.Client{Timeout: timeout}
	resp, err := client.Get(url)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("GET %s: status %d", url, resp.StatusCode)
	}
	return json.NewDecoder(resp.Body).Decode(dest)
}

// pythonExecutable prefers the project venv, then python3/python on PATH.
func pythonExecutable(root string) (string, error) {
	candidates := []string{
		filepath.Join(root, "backend-python", "venv", "Scripts", "python.exe"),
		filepath.Join(root, "backend-python", "venv", "bin", "python"),
	}
	for _, candidate := range candidates {
		if info, err := os.Stat(candidate); err == nil && !info.IsDir() {
			return candidate, nil
		}
	}
	for _, name := range []string{"python3", "python"} {
		if path, err := exec.LookPath(name); err == nil {
			return path, nil
		}
	}
	return "", fmt.Errorf("no Python interpreter found")
}

// freePort reserves an ephemeral port and returns it.
func freePort(t *testing.T) int {
	t.Helper()
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	port := listener.Addr().(*net.TCPAddr).Port
	if err := listener.Close(); err != nil {
		t.Fatal(err)
	}
	return port
}

// modelAPI returns the Python model API base URL, spawning a server when
// none is running.  The server is shared by every test in this package (the
// first predict pays the multi-minute ONNX load of model.onnx once) and is
// killed by TestMain.
func modelAPI(t *testing.T) string {
	t.Helper()

	apiMu.Lock()
	if apiBaseURL != "" {
		base := apiBaseURL
		apiMu.Unlock()
		return base
	}
	apiMu.Unlock()

	if fromEnv := os.Getenv("AMBATUCODE_MODEL_API_URL"); fromEnv != "" {
		base := strings.TrimRight(fromEnv, "/")
		if !apiReachable(base) {
			t.Skipf("AMBATUCODE_MODEL_API_URL=%s is not reachable", fromEnv)
		}
		apiMu.Lock()
		apiBaseURL = base
		apiMu.Unlock()
		return base
	}

	if apiReachable(defaultAPIURL) {
		apiMu.Lock()
		apiBaseURL = defaultAPIURL
		apiMu.Unlock()
		return defaultAPIURL
	}

	root := repoRoot(t)
	python, err := pythonExecutable(root)
	if err != nil {
		t.Skipf("no Python backend available: %v", err)
	}

	port := freePort(t)
	base := fmt.Sprintf("http://127.0.0.1:%d", port)
	cmd := exec.Command(python, "-m", "uvicorn", "main:app",
		"--host", "127.0.0.1", "--port", strconv.Itoa(port), "--log-level", "warning")
	cmd.Dir = filepath.Join(root, "backend-python")
	cmd.Stdout = &spawnLog
	cmd.Stderr = &spawnLog
	if err := cmd.Start(); err != nil {
		t.Skipf("cannot start the Python backend: %v", err)
	}
	spawnedCmd = cmd

	deadline := time.Now().Add(90 * time.Second)
	for time.Now().Before(deadline) {
		if apiReachable(base) {
			apiMu.Lock()
			apiBaseURL = base
			apiMu.Unlock()
			return base
		}
		time.Sleep(500 * time.Millisecond)
	}
	t.Fatalf("Python backend did not become ready:\n%s", spawnLog.String())
	return base
}

// TestMain kills a backend spawned by modelAPI once every test is done.
func TestMain(m *testing.M) {
	code := m.Run()
	if spawnedCmd != nil && spawnedCmd.Process != nil {
		_ = spawnedCmd.Process.Kill()
		_, _ = spawnedCmd.Process.Wait()
	}
	os.Exit(code)
}

// --- npy / npz reading ------------------------------------------------------

// readNpy parses a .npy payload into float32 elements plus the shape.
func readNpy(data []byte) (npyArray, error) {
	if len(data) < 10 || !bytes.Equal(data[:6], []byte("\x93NUMPY")) {
		return npyArray{}, fmt.Errorf("not an npy payload")
	}
	version := data[6]
	var headerLen int
	var headerStart int
	if version == 1 {
		headerLen = int(binary.LittleEndian.Uint16(data[8:10]))
		headerStart = 10
	} else {
		headerLen = int(binary.LittleEndian.Uint32(data[8:12]))
		headerStart = 12
	}
	if headerStart+headerLen > len(data) {
		return npyArray{}, fmt.Errorf("npy header out of range")
	}
	header := string(data[headerStart : headerStart+headerLen])
	body := data[headerStart+headerLen:]

	descr := npyField(header, "descr")
	if descr != "<f4" && descr != "<f8" {
		return npyArray{}, fmt.Errorf("unsupported npy dtype %q", descr)
	}

	var shape []int
	for _, part := range strings.Split(strings.Trim(npyField(header, "shape"), "()"), ",") {
		part = strings.TrimSpace(part)
		if part == "" {
			continue
		}
		n, err := strconv.Atoi(part)
		if err != nil {
			return npyArray{}, fmt.Errorf("bad shape in %q", header)
		}
		shape = append(shape, n)
	}

	count := 1
	for _, n := range shape {
		count *= n
	}
	values := make([]float32, count)
	if descr == "<f4" {
		if len(body) < count*4 {
			return npyArray{}, fmt.Errorf("npy body too short")
		}
		for i := 0; i < count; i++ {
			values[i] = math.Float32frombits(binary.LittleEndian.Uint32(body[i*4:]))
		}
	} else {
		if len(body) < count*8 {
			return npyArray{}, fmt.Errorf("npy body too short")
		}
		for i := 0; i < count; i++ {
			values[i] = float32(math.Float64frombits(binary.LittleEndian.Uint64(body[i*8:])))
		}
	}
	return npyArray{data: values, shape: shape}, nil
}

// npyField extracts 'key': value from the npy header dict.
func npyField(header, key string) string {
	marker := "'" + key + "'"
	idx := strings.Index(header, marker)
	if idx < 0 {
		return ""
	}
	rest := strings.TrimSpace(header[idx+len(marker):])
	rest = strings.TrimSpace(strings.TrimPrefix(rest, ":"))
	if strings.HasPrefix(rest, "[") || strings.HasPrefix(rest, "(") {
		open := rest[0]
		closing := byte(')')
		if open == '[' {
			closing = ']'
		}
		if end := strings.IndexByte(rest, closing); end >= 0 {
			return rest[:end+1]
		}
		return rest
	}
	end := strings.IndexAny(rest, ",}\n")
	if end < 0 {
		return strings.Trim(rest, "'\"")
	}
	return strings.Trim(strings.TrimSpace(rest[:end]), "'\"")
}

// loadGoldenNpz reads golden_vectors.npz (a zip of .npy files).
func loadGoldenNpz(t *testing.T, path string) map[string]npyArray {
	t.Helper()
	archive, err := zip.OpenReader(path)
	if err != nil {
		t.Fatal(err)
	}
	defer archive.Close()

	out := map[string]npyArray{}
	for _, entry := range archive.File {
		if !strings.HasSuffix(entry.Name, ".npy") {
			continue
		}
		reader, err := entry.Open()
		if err != nil {
			t.Fatal(err)
		}
		payload, err := io.ReadAll(reader)
		reader.Close()
		if err != nil {
			t.Fatal(err)
		}
		array, err := readNpy(payload)
		if err != nil {
			t.Fatalf("%s: %v", entry.Name, err)
		}
		out[strings.TrimSuffix(entry.Name, ".npy")] = array
	}
	return out
}

// wavFromFloat32 wraps 16 kHz mono float32 samples in an IEEE-float WAV so
// the API decodes them without any quantisation.
func wavFromFloat32(samples []float32) []byte {
	dataSize := len(samples) * 4
	buf := new(bytes.Buffer)
	buf.WriteString("RIFF")
	_ = binary.Write(buf, binary.LittleEndian, uint32(4+8+16+8+dataSize))
	buf.WriteString("WAVE")
	buf.WriteString("fmt ")
	_ = binary.Write(buf, binary.LittleEndian, uint32(16))
	_ = binary.Write(buf, binary.LittleEndian, uint16(3)) // WAVE_FORMAT_IEEE_FLOAT
	_ = binary.Write(buf, binary.LittleEndian, uint16(1)) // mono
	_ = binary.Write(buf, binary.LittleEndian, uint32(16000))
	_ = binary.Write(buf, binary.LittleEndian, uint32(16000*4)) // byte rate
	_ = binary.Write(buf, binary.LittleEndian, uint16(4))       // block align
	_ = binary.Write(buf, binary.LittleEndian, uint16(32))      // bits
	buf.WriteString("data")
	_ = binary.Write(buf, binary.LittleEndian, uint32(dataSize))
	for _, sample := range samples {
		_ = binary.Write(buf, binary.LittleEndian, math.Float32bits(sample))
	}
	return buf.Bytes()
}

// --- tests ------------------------------------------------------------------

// TestGoAndPythonShareTheTrainedThreshold asserts the Go mapper (which reads
// ml_models/labels.json) fires at exactly the threshold the Python API serves.
func TestGoAndPythonShareTheTrainedThreshold(t *testing.T) {
	base := modelAPI(t)

	var catalog modelCatalog
	if err := getJSON(t, base+"/api/models", 10*time.Second, &catalog); err != nil {
		t.Fatal(err)
	}

	if catalog.ConfidenceThreshold != trainedThreshold {
		t.Errorf("Python confidence_threshold = %v, want %v",
			catalog.ConfidenceThreshold, trainedThreshold)
	}
	if catalog.DefaultModel != "random_forest" {
		t.Errorf("default_model = %q, want random_forest", catalog.DefaultModel)
	}
	if len(catalog.Labels) != 27 {
		t.Errorf("labels = %d, want 27", len(catalog.Labels))
	}
	if catalog.FeatureDim != 273 {
		t.Errorf("feature_dim = %d, want 273", catalog.FeatureDim)
	}
	// Thresholds are calibrated per model (calibration_all_models.csv), so only
	// the recommended/default model must match labels.json exactly. Every model
	// still has to expose a usable operating point.
	for _, model := range catalog.Models {
		if model.Threshold <= 0 || model.Threshold >= 1 {
			t.Errorf("model %s threshold = %v, want a value in (0, 1)",
				model.ID, model.Threshold)
		}
		if model.Recommended && model.Threshold != trainedThreshold {
			t.Errorf("model %s (recommended) threshold = %v, want %v",
				model.ID, model.Threshold, trainedThreshold)
		}
		if model.Available && model.FeatureDim != 273 {
			t.Errorf("model %s feature_dim = %d, want 273",
				model.ID, model.FeatureDim)
		}
	}

	mapper, err := voice.LoadCommandMapper(nil)
	if err != nil {
		t.Fatal(err)
	}
	if mapper.ConfidenceThreshold() != catalog.ConfidenceThreshold {
		t.Errorf("Go threshold = %v, Python threshold = %v",
			mapper.ConfidenceThreshold(), catalog.ConfidenceThreshold)
	}
}

// TestPythonPredictReproducesGoldenOutputs sends a golden waveform to the
// Python predict endpoint and compares it with golden_outputs.json.
func TestPythonPredictReproducesGoldenOutputs(t *testing.T) {
	base := modelAPI(t)
	root := repoRoot(t)

	vectors := loadGoldenNpz(t,
		filepath.Join(root, "backend-python", "tests", "data", "golden_vectors.npz"))
	raw, err := os.ReadFile(
		filepath.Join(root, "backend-python", "ml_models", "golden_outputs.json"))
	if err != nil {
		t.Fatal(err)
	}
	var expected []goldenCase
	if err := json.Unmarshal(raw, &expected); err != nil {
		t.Fatal(err)
	}
	if len(expected) != 3 {
		t.Fatalf("golden_outputs.json has %d cases, want 3", len(expected))
	}

	client := &http.Client{Timeout: 60 * time.Second}

	// Absorb the one-time numba/librosa warm-up before timing golden clips.
	// The first predict also pays the (slow) ONNX load of model.onnx, which
	// can take several minutes for this export, hence the generous timeout.
	warmupClient := &http.Client{Timeout: 600 * time.Second}
	warmup := append([]byte(nil), wavFromFloat32(make([]float32, 16000))...)
	if resp, err := warmupClient.Post(base+"/api/models/predict?model=random_forest",
		"audio/wav", bytes.NewReader(warmup)); err == nil {
		io.Copy(io.Discard, resp.Body)
		resp.Body.Close()
	} else {
		t.Logf("warm-up predict failed (continuing): %v", err)
	}

	for index, testCase := range expected {
		key := fmt.Sprintf("wav_%d", index)
		clip, ok := vectors[key]
		if !ok {
			t.Fatalf("golden_vectors.npz has no %s", key)
		}
		if len(clip.shape) != 1 || clip.shape[0] != 16000 {
			t.Fatalf("%s shape = %v, want [16000]", key, clip.shape)
		}

		body := wavFromFloat32(clip.data)
		start := time.Now()
		resp, err := client.Post(
			base+"/api/models/predict?model=random_forest", "audio/wav",
			bytes.NewReader(body))
		if err != nil {
			t.Fatalf("%s: %v", key, err)
		}
		payload, err := io.ReadAll(resp.Body)
		resp.Body.Close()
		if err != nil {
			t.Fatalf("%s: %v", key, err)
		}
		latency := time.Since(start)
		if resp.StatusCode != http.StatusOK {
			t.Fatalf("%s: status %d: %s", key, resp.StatusCode, payload)
		}

		var got struct {
			Label      string       `json:"label"`
			Confidence float64      `json:"confidence"`
			TopK       []goldenTopK `json:"top_k"`
		}
		if err := json.Unmarshal(payload, &got); err != nil {
			t.Fatalf("%s: %v", key, err)
		}

		t.Logf("%s (%s): label=%s confidence=%.4f e2e=%s",
			key, testCase.File, got.Label, got.Confidence, latency)

		if got.Label != testCase.Output.Label {
			t.Errorf("%s: label = %q, want %q", key, got.Label, testCase.Output.Label)
		}
		if diff := got.Confidence - testCase.Output.Confidence; diff < -goldenTolerance || diff > goldenTolerance {
			t.Errorf("%s: confidence = %.6f, want %.6f (±%v)",
				key, got.Confidence, testCase.Output.Confidence, goldenTolerance)
		}

		// The notebook recorded the top-3; the API returns a longer list.
		want := testCase.Output.TopK
		if len(got.TopK) < len(want) {
			t.Errorf("%s: top_k has %d entries, want at least %d",
				key, len(got.TopK), len(want))
			continue
		}
		for i, wantEntry := range want {
			if got.TopK[i].Label != wantEntry.Label {
				t.Errorf("%s: top_k[%d] = %q, want %q",
					key, i, got.TopK[i].Label, wantEntry.Label)
			}
			if diff := got.TopK[i].Confidence - wantEntry.Confidence; diff < -goldenTolerance || diff > goldenTolerance {
				t.Errorf("%s: top_k[%d] confidence = %.6f, want %.6f (±%v)",
					key, i, got.TopK[i].Confidence, wantEntry.Confidence, goldenTolerance)
			}
		}
	}
}
