export interface VoiceAction {
  action: string;
  params?: Record<string, unknown>;
}

export interface VoiceTopK {
  label: string;
  confidence: number;
}

export interface VoiceResult {
  label: string;
  confidence: number;
  top_k?: VoiceTopK[];
  inference_ms?: number;
  feature_ms?: number;
  e2e_ms?: number;
  threshold?: number;
  reason?: string;
  action?: VoiceAction | null;
  model?: string;
  classifier?: string;
}

export interface VoiceModelMetrics {
  val_macro_f1?: number;
  test_accuracy?: number;
  test_macro_f1?: number;
  inference_ms?: number;
  e2e_ms?: number;
  size_mb?: number;
}

export interface VoiceModelInfo {
  id: string;
  name: string;
  description: string;
  input: string;
  recommended?: boolean;
  experimental?: boolean;
  available: boolean;
  feature_dim: number;
  threshold: number;
  labels: number;
  metrics: VoiceModelMetrics;
  error?: string | null;
}

export const MODEL_API_URL = (
  process.env.NEXT_PUBLIC_MODEL_API_URL ?? 'http://127.0.0.1:8000'
).replace(/\/$/, '');

export const MODEL_WS_URL =
  process.env.NEXT_PUBLIC_MODEL_WS_URL ?? 'ws://127.0.0.1:8000/api/voice/stream';

export const STUB_MODEL: VoiceModelInfo = {
  id: 'stub',
  name: 'Stub demo (Go)',
  description:
    'Deterministic placeholder on the Go engine. It does not listen to the audio; use it to test the editor actions.',
  input: 'none',
  available: true,
  feature_dim: 78,
  // Same threshold as the backend default model (calibration_all_models.csv).
  threshold: 0.26,
  labels: 37,
  metrics: {},
};

export const FALLBACK_MODELS: VoiceModelInfo[] = [
  {
    id: 'svm',
    name: 'SVM (RBF)',
    description: 'Best validation macro-F1; 273-dim pooled MFCC input.',
    input: 'pooled',
    available: true,
    feature_dim: 273,
    threshold: 0.513,
    labels: 27,
    metrics: {
      val_macro_f1: 0.7818,
      test_accuracy: 0.7662,
      test_macro_f1: 0.7616,
      inference_ms: 16.66,
      e2e_ms: 23.17,
      size_mb: 39.45,
    },
  },
  {
    id: 'random_forest',
    name: 'Random Forest',
    description:
      'The deployed model.onnx export and the training notebook\u2019s selected model (BEST).',
    input: 'pooled',
    recommended: true,
    available: true,
    feature_dim: 273,
    threshold: 0.26,
    labels: 27,
    metrics: {
      val_macro_f1: 0.7468,
      test_accuracy: 0.7264,
      test_macro_f1: 0.7154,
      inference_ms: 5.08,
      e2e_ms: 11.59,
      size_mb: 202.8,
    },
  },
  {
    id: 'knn',
    name: 'k-NN',
    description: 'Distance-weighted neighbours over the pooled MFCC vector.',
    input: 'pooled',
    available: true,
    feature_dim: 273,
    threshold: 0.459,
    labels: 27,
    metrics: {
      val_macro_f1: 0.7077,
      test_accuracy: 0.6979,
      test_macro_f1: 0.6803,
      inference_ms: 23.56,
      e2e_ms: 30.08,
      size_mb: 81.23,
    },
  },
  {
    id: 'gmm_hmm',
    name: 'GMM-HMM',
    description: 'Sequence baseline over 49 MFCC frames (every other hop).',
    input: 'sequence',
    experimental: true,
    available: true,
    feature_dim: 273,
    threshold: 0.791,
    labels: 27,
    metrics: {
      val_macro_f1: 0.6737,
      test_accuracy: 0.6437,
      test_macro_f1: 0.6571,
      inference_ms: 57.67,
      e2e_ms: 64.18,
      size_mb: 0.25,
    },
  },
  {
    id: 'dtw',
    name: 'DTW templates',
    description: 'Nearest-template dynamic time warping baseline.',
    input: 'sequence',
    experimental: true,
    available: true,
    feature_dim: 273,
    threshold: 0.143,
    labels: 27,
    metrics: {
      val_macro_f1: 0.1731,
      test_accuracy: 0.153,
      test_macro_f1: 0.1571,
      inference_ms: 8.14,
      e2e_ms: 14.65,
      size_mb: 1.45,
    },
  },
];

export async function fetchVoiceModels(signal?: AbortSignal): Promise<VoiceModelInfo[]> {
  const response = await fetch(`${MODEL_API_URL}/api/models`, {
    cache: 'no-store',
    signal,
  });
  if (!response.ok) {
    throw new Error(`Model catalog request failed (${response.status})`);
  }
  const data = (await response.json()) as { models?: VoiceModelInfo[] };
  if (!Array.isArray(data.models) || data.models.length === 0) {
    throw new Error('Model catalog is empty');
  }
  return data.models;
}

export async function predictWav(model: string, file: Blob): Promise<VoiceResult> {
  const response = await fetch(
    `${MODEL_API_URL}/api/models/predict?model=${encodeURIComponent(model)}`,
    {
      method: 'POST',
      headers: {
        'Content-Type': file.type || 'application/octet-stream',
      },
      body: file,
    }
  );
  if (!response.ok) {
    let detail = `Prediction failed (${response.status})`;
    try {
      const body = (await response.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // keep the status-based message
    }
    throw new Error(detail);
  }
  return (await response.json()) as VoiceResult;
}
