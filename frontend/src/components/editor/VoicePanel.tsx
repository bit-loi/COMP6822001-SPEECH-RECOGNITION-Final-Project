'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Cpu,
  Loader2,
  Mic,
  RefreshCw,
  Square,
  Upload,
  Wifi,
  WifiOff,
} from 'lucide-react';

import {
  FALLBACK_MODELS,
  MODEL_WS_URL,
  STUB_MODEL,
  fetchVoiceModels,
  predictWav,
  type VoiceAction,
  type VoiceModelInfo,
  type VoiceResult,
} from '@/lib/voiceModels';
import {
  IGNORED_LABELS,
  RECOGNIZED_WITHOUT_EFFECT,
  UNHANDLED_ACTIONS,
  VOICE_COMMAND_GROUPS,
} from '@/lib/voiceCommandGuide';

export type { VoiceAction } from '@/lib/voiceModels';

interface VoicePanelProps {
  onAction: (action: VoiceAction | null) => void;
}

type ConnectionState = 'connecting' | 'online' | 'offline';
type CaptureState = 'idle' | 'listening' | 'processing';
type CatalogState = 'checking' | 'online' | 'offline';
type ResultSource = 'live' | 'file';

interface ReadyInfo {
  model?: string;
  classifier?: string;
  feature_dim?: number;
  confidence_threshold?: number;
}

const GO_VOICE_WS_URL =
  process.env.NEXT_PUBLIC_VOICE_WS_URL ?? 'ws://127.0.0.1:3002/ws/voice';
const TARGET_SAMPLE_RATE = 16000;

// Inlined AudioWorklet source: no extra asset or bundler configuration needed.
// The processor batches 2048 frames before posting, so the WebSocket receives
// the same manageable chunk size as the old ScriptProcessorNode path.
const PCM_CAPTURE_PROCESSOR = 'ambatucode-pcm-capture';
const PCM_CAPTURE_WORKLET = `
class AmbatuCodePcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buffer = new Float32Array(2048);
    this.offset = 0;
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;

    let index = 0;
    while (index < channel.length) {
      const take = Math.min(channel.length - index, this.buffer.length - this.offset);
      this.buffer.set(channel.subarray(index, index + take), this.offset);
      this.offset += take;
      index += take;

      if (this.offset === this.buffer.length) {
        const chunk = this.buffer.slice();
        this.port.postMessage(chunk, [chunk.buffer]);
        this.offset = 0;
      }
    }

    return true;
  }
}

registerProcessor('${PCM_CAPTURE_PROCESSOR}', AmbatuCodePcmCapture);
`;

function resampleTo16k(input: Float32Array, inputRate: number): Float32Array {
  if (inputRate === TARGET_SAMPLE_RATE) return input;

  const ratio = inputRate / TARGET_SAMPLE_RATE;
  const outputLength = Math.round(input.length / ratio);
  const output = new Float32Array(outputLength);
  let outputIndex = 0;
  let inputIndex = 0;

  while (outputIndex < outputLength) {
    const nextInputIndex = Math.round((outputIndex + 1) * ratio);
    let sum = 0;
    let count = 0;

    for (let i = inputIndex; i < nextInputIndex && i < input.length; i++) {
      sum += input[i];
      count++;
    }

    output[outputIndex] = count > 0 ? sum / count : 0;
    outputIndex++;
    inputIndex = nextInputIndex;
  }

  return output;
}

function floatToPcm16(samples: Float32Array): ArrayBuffer {
  const buffer = new ArrayBuffer(samples.length * 2);
  const view = new DataView(buffer);

  for (let i = 0; i < samples.length; i++) {
    const sample = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(i * 2, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true);
  }

  return buffer;
}

function percent(value: number | undefined): string {
  if (value === undefined || Number.isNaN(value)) return '—';
  return `${(value * 100).toFixed(1)}%`;
}

function metric(value: number | undefined, digits = 1, suffix = ''): string {
  if (value === undefined || Number.isNaN(value)) return '—';
  return `${value.toFixed(digits)}${suffix}`;
}

function reasonLabel(result: VoiceResult): string {
  switch (result.reason) {
    case 'mapped':
      return 'Action mapped';
    case 'below_threshold':
      return `Below ${percent(result.threshold ?? 0.26)} threshold`;
    case 'no_action_word':
      return 'Recognised, but this word has no editor action';
    case 'unknown_label':
      return 'Label is not in the command map';
    default:
      return result.reason ?? '';
  }
}

export const VoicePanel: React.FC<VoicePanelProps> = ({ onAction }) => {
  const [models, setModels] = useState<VoiceModelInfo[]>(FALLBACK_MODELS);
  const [selectedModelId, setSelectedModelId] = useState('stub');
  const [catalogState, setCatalogState] = useState<CatalogState>('checking');
  const [connection, setConnection] = useState<ConnectionState>('connecting');
  const [captureState, setCaptureState] = useState<CaptureState>('idle');
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [readyInfo, setReadyInfo] = useState<ReadyInfo | null>(null);
  const [result, setResult] = useState<{ data: VoiceResult; source: ResultSource } | null>(
    null
  );
  const [fileBusy, setFileBusy] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);

  const socketRef = useRef<WebSocket | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const audioContextRef = useRef<AudioContext | null>(null);
  const sourceRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const processorRef = useRef<AudioWorkletNode | ScriptProcessorNode | null>(null);
  const sinkRef = useRef<GainNode | null>(null);
  const recordingRef = useRef(false);
  const onActionRef = useRef(onAction);
  // Set once the user picks a model themselves; until then the catalog may
  // auto-select the recommended one on every (re)load.
  const modelTouchedRef = useRef(false);
  const processingTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearProcessingTimer = useCallback(() => {
    if (processingTimerRef.current) {
      clearTimeout(processingTimerRef.current);
      processingTimerRef.current = null;
    }
  }, []);

  useEffect(() => {
    onActionRef.current = onAction;
  }, [onAction]);

  const allModels = useMemo(() => [STUB_MODEL, ...models], [models]);
  const activeModel = allModels.find((model) => model.id === selectedModelId) ?? STUB_MODEL;
  const isStub = selectedModelId === 'stub';

  const releaseAudio = useCallback(() => {
    recordingRef.current = false;
    processorRef.current?.disconnect();
    sinkRef.current?.disconnect();
    sourceRef.current?.disconnect();
    streamRef.current?.getTracks().forEach((track) => track.stop());

    processorRef.current = null;
    sinkRef.current = null;
    sourceRef.current = null;
    streamRef.current = null;

    if (audioContextRef.current) {
      void audioContextRef.current.close();
      audioContextRef.current = null;
    }
  }, []);

  const refreshCatalog = useCallback(async () => {
    setCatalogState('checking');
    try {
      const catalog = await fetchVoiceModels();
      setModels(catalog);
      setCatalogState('online');
      // Auto-pick the recommended model until the user chooses one themselves.
      // A failed first fetch must not lock the panel onto the Go stub, or the
      // Retry button would never move it onto a trained model and spoken
      // commands would keep hitting the placeholder classifier.
      if (!modelTouchedRef.current) {
        const recommended =
          catalog.find((model) => model.recommended && model.available) ??
          catalog.find((model) => model.available);
        if (recommended) setSelectedModelId(recommended.id);
      }
    } catch {
      setCatalogState('offline');
    }
  }, []);

  useEffect(() => {
    void refreshCatalog();
  }, [refreshCatalog]);

  useEffect(() => {
    let disposed = false;
    let reconnectTimer: ReturnType<typeof setTimeout> | undefined;
    const modelId = selectedModelId;
    const wsUrl =
      modelId === 'stub'
        ? GO_VOICE_WS_URL
        : `${MODEL_WS_URL}?model=${encodeURIComponent(modelId)}`;

    setConnection('connecting');
    setError(null);
    setNotice(null);
    setReadyInfo(null);
    setResult(null);
    setFileError(null);

    const connect = () => {
      if (disposed) return;

      setConnection('connecting');
      const socket = new WebSocket(wsUrl);
      socketRef.current = socket;

      socket.onopen = () => {
        if (disposed) return;
        // The engine becomes usable only after its `ready` message: the
        // server may still be loading the model when the socket opens.
        setConnection('connecting');
        setError(null);
      };

      socket.onmessage = (event) => {
        if (disposed) return;

        try {
          const data = JSON.parse(String(event.data)) as {
            type?: string;
            message?: string;
            model?: string;
            classifier?: string;
            feature_dim?: number;
            confidence_threshold?: number;
          } & VoiceResult;

          if (data.type === 'ready') {
            clearProcessingTimer();
            setConnection('online');
            setReadyInfo({
              model: data.model,
              classifier: data.classifier,
              feature_dim: data.feature_dim,
              confidence_threshold: data.confidence_threshold,
            });
            return;
          }

          if (data.type === 'speech_start') {
            setNotice(null);
            return;
          }

          if (data.type === 'no_speech') {
            clearProcessingTimer();
            setNotice(data.message ?? 'No speech detected. Try again.');
            setCaptureState('idle');
            return;
          }

          if (data.type === 'error') {
            clearProcessingTimer();
            setError(data.message ?? 'Voice engine error');
            setCaptureState(recordingRef.current ? 'listening' : 'idle');
            return;
          }

          if (data.type === 'result') {
            clearProcessingTimer();
            setResult({ data, source: 'live' });
            setNotice(null);
            setCaptureState(recordingRef.current ? 'listening' : 'idle');
            onActionRef.current(data.action ?? null);
          }
        } catch {
          setError('Received an invalid message from the voice engine.');
          setCaptureState('idle');
        }
      };

      socket.onerror = () => {
        socket.close();
      };

      socket.onclose = () => {
        if (disposed) return;
        clearProcessingTimer();
        releaseAudio();
        setConnection('offline');
        setCaptureState('idle');
        reconnectTimer = setTimeout(connect, 2000);
      };
    };

    connect();

    return () => {
      disposed = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      clearProcessingTimer();
      releaseAudio();
      // The old connection is gone, so any in-flight capture is too. Without
      // this the panel could stay on "Recognizing…" forever after a model
      // switch: the timer is cleared but the state never changes again.
      setCaptureState('idle');
      socketRef.current?.close();
      socketRef.current = null;
    };
  }, [selectedModelId, releaseAudio, clearProcessingTimer]);

  const startListening = async () => {
    const socket = socketRef.current;
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      setError(
        isStub
          ? 'Go voice engine is offline. Start backend-go on port 3002.'
          : 'Model server is offline. Start backend-python on port 8000.'
      );
      return;
    }

    try {
      setError(null);
      setNotice(null);
      setResult(null);

      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });

      const AudioContextClass =
        window.AudioContext ??
        (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;

      if (!AudioContextClass) {
        throw new Error('Web Audio API is not available in this browser.');
      }

      const audioContext = new AudioContextClass();
      await audioContext.resume();

      const source = audioContext.createMediaStreamSource(stream);
      const sendChunk = (input: Float32Array) => {
        if (!recordingRef.current) return;

        const activeSocket = socketRef.current;
        if (!activeSocket || activeSocket.readyState !== WebSocket.OPEN) return;

        const resampled = resampleTo16k(input, audioContext.sampleRate);
        activeSocket.send(floatToPcm16(resampled));
      };

      let processor: AudioWorkletNode | ScriptProcessorNode;
      if (audioContext.audioWorklet) {
        const workletUrl = URL.createObjectURL(
          new Blob([PCM_CAPTURE_WORKLET], { type: 'application/javascript' })
        );
        try {
          await audioContext.audioWorklet.addModule(workletUrl);
        } finally {
          URL.revokeObjectURL(workletUrl);
        }

        const worklet = new AudioWorkletNode(audioContext, PCM_CAPTURE_PROCESSOR, {
          numberOfInputs: 1,
          numberOfOutputs: 1,
          outputChannelCount: [1],
        });
        worklet.port.onmessage = (event: MessageEvent<Float32Array>) => {
          sendChunk(event.data);
        };

        // A muted gain node keeps the worklet in the rendering graph without
        // echoing the microphone back to the speakers.
        const sink = audioContext.createGain();
        sink.gain.value = 0;
        source.connect(worklet);
        worklet.connect(sink);
        sink.connect(audioContext.destination);
        sinkRef.current = sink;
        processor = worklet;
      } else {
        // Fallback for browsers without AudioWorklet support.
        const legacy = audioContext.createScriptProcessor(4096, 1, 1);
        legacy.onaudioprocess = (event) => {
          sendChunk(event.inputBuffer.getChannelData(0));
        };
        source.connect(legacy);
        legacy.connect(audioContext.destination);
        processor = legacy;
      }

      streamRef.current = stream;
      audioContextRef.current = audioContext;
      sourceRef.current = source;
      processorRef.current = processor;
      recordingRef.current = true;
      setCaptureState('listening');
    } catch (err) {
      if (err instanceof DOMException && err.name === 'NotAllowedError') {
        setError('Microphone access denied. Allow microphone permission in your browser.');
      } else {
        setError(err instanceof Error ? err.message : 'Failed to start the microphone.');
      }
      releaseAudio();
      setCaptureState('idle');
    }
  };

  const stopListening = useCallback(() => {
    releaseAudio();

    const socket = socketRef.current;
    if (socket?.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type: 'flush' }));
      setCaptureState('processing');
      clearProcessingTimer();
      processingTimerRef.current = setTimeout(() => {
        processingTimerRef.current = null;
        setCaptureState('idle');
        setNotice('The model did not respond. Tap the mic and try again.');
      }, 15000);
    } else {
      setCaptureState('idle');
    }
  }, [releaseAudio, clearProcessingTimer]);

  const toggleMic = () => {
    if (captureState === 'listening') {
      stopListening();
    } else if (captureState === 'idle' && connection === 'online') {
      void startListening();
    }
  };

  const handleFile = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;

    if (isStub) {
      setFileError('Choose a trained model to test a WAV file.');
      return;
    }

    setFileBusy(true);
    setFileError(null);
    setNotice(null);
    try {
      const data = await predictWav(selectedModelId, file);
      setResult({ data, source: 'file' });
    } catch (err) {
      setFileError(err instanceof Error ? err.message : 'Prediction failed.');
    } finally {
      setFileBusy(false);
    }
  };

  const ConnectionIcon =
    connection === 'online' ? Wifi : connection === 'connecting' ? Loader2 : WifiOff;
  const connectionLabel =
    connection === 'online'
      ? 'Engine connected'
      : connection === 'connecting'
        ? 'Connecting to engine'
        : 'Engine offline';

  const statusText =
    captureState === 'listening'
      ? 'Listening — tap to stop'
      : captureState === 'processing'
        ? 'Recognizing…'
        : connection === 'online'
          ? isStub
            ? 'Tap the mic and say a command'
            : 'Tap the mic and say a command — the selected model will classify it'
          : connection === 'connecting'
            ? isStub
              ? 'Connecting to the Go engine…'
              : 'Connecting to the model server…'
            : isStub
              ? 'Start backend-go on port 3002, then tap the mic'
              : 'Start backend-python on port 8000, then tap the mic';

  const micDisabled = connection !== 'online' || captureState === 'processing';
  const metrics = activeModel.metrics;

  return (
    <aside className="w-[360px] flex-shrink-0 flex flex-col border-l border-gray-200 dark:border-zinc-800 bg-white dark:bg-[#1e1e1e]">
      <div className="px-4 py-3 border-b border-gray-200 dark:border-zinc-800 flex items-center justify-between">
        <div>
          <h2 className="text-sm font-semibold text-gray-900 dark:text-white">Voice Models</h2>
          <p className="text-[11px] text-gray-500 dark:text-gray-400">
            Classical speech recognition
          </p>
        </div>
        <span
          className="flex items-center gap-1.5 text-[10px] font-medium text-gray-500 dark:text-gray-400"
          title={connectionLabel}
        >
          <ConnectionIcon
            className={`w-3.5 h-3.5 ${
              connection === 'online'
                ? 'text-green-500'
                : connection === 'connecting'
                  ? 'text-amber-500 animate-spin'
                  : 'text-red-500'
            }`}
          />
          {connection === 'online' ? 'Online' : connection === 'connecting' ? 'Connecting' : 'Offline'}
        </span>
      </div>

      <div className="flex-1 overflow-y-auto">
        <section className="px-4 py-3 border-b border-gray-200 dark:border-zinc-800 space-y-2">
          <div className="flex items-center justify-between">
            <label
              htmlFor="voice-model-select"
              className="text-[10px] font-semibold uppercase tracking-wide text-gray-400 dark:text-gray-500"
            >
              Recognition model
            </label>
            <span className="text-[10px] text-gray-400 dark:text-gray-500">
              {catalogState === 'online'
                ? `${models.length} trained`
                : catalogState === 'checking'
                  ? 'Checking…'
                  : 'Catalog offline'}
            </span>
          </div>

          <select
            id="voice-model-select"
            value={selectedModelId}
            onChange={(event) => {
              modelTouchedRef.current = true;
              setSelectedModelId(event.target.value);
            }}
            className="w-full rounded-md border border-gray-200 dark:border-zinc-700 bg-gray-50 dark:bg-zinc-900 px-2.5 py-2 text-xs text-gray-800 dark:text-gray-100 outline-none focus:border-purple-500"
          >
            <optgroup label="Trained classical models">
              {models.map((model) => (
                <option key={model.id} value={model.id} disabled={!model.available}>
                  {model.name}
                  {model.recommended ? ' ★' : ''}
                  {model.experimental ? ' (experimental)' : ''}
                </option>
              ))}
            </optgroup>
            <optgroup label="Demo">
              <option value="stub">Stub demo (Go)</option>
            </optgroup>
          </select>

          <div className="rounded-lg border border-gray-200 dark:border-zinc-800 bg-gray-50 dark:bg-zinc-900/60 p-3">
            <div className="flex items-start justify-between gap-2">
              <div>
                <div className="flex items-center gap-1.5">
                  <Cpu className="w-3.5 h-3.5 text-purple-500" />
                  <p className="text-xs font-semibold text-gray-900 dark:text-white">
                    {readyInfo?.classifier ?? activeModel.name}
                  </p>
                </div>
                <p className="mt-1 text-[10px] leading-relaxed text-gray-500 dark:text-gray-400">
                  {activeModel.description}
                </p>
              </div>
              <div className="flex flex-shrink-0 gap-1">
                {activeModel.recommended && (
                  <span className="rounded-full bg-purple-100 dark:bg-purple-900/40 px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wide text-purple-700 dark:text-purple-300">
                    Best
                  </span>
                )}
                {activeModel.experimental && (
                  <span className="rounded-full bg-amber-100 dark:bg-amber-900/40 px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wide text-amber-700 dark:text-amber-300">
                    Experimental
                  </span>
                )}
              </div>
            </div>

            {!isStub && (
              <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 border-t border-gray-200 dark:border-zinc-800 pt-2 text-[10px]">
                <div className="flex justify-between gap-1">
                  <span className="text-gray-500 dark:text-gray-400">Test acc</span>
                  <span className="font-medium text-gray-800 dark:text-gray-200">
                    {percent(metrics.test_accuracy)}
                  </span>
                </div>
                <div className="flex justify-between gap-1">
                  <span className="text-gray-500 dark:text-gray-400">Macro F1</span>
                  <span className="font-medium text-gray-800 dark:text-gray-200">
                    {percent(metrics.test_macro_f1)}
                  </span>
                </div>
                <div className="flex justify-between gap-1">
                  <span className="text-gray-500 dark:text-gray-400">Inference</span>
                  <span className="font-medium text-gray-800 dark:text-gray-200">
                    {metric(metrics.inference_ms, 1, ' ms')}
                  </span>
                </div>
                <div className="flex justify-between gap-1">
                  <span className="text-gray-500 dark:text-gray-400">Size</span>
                  <span className="font-medium text-gray-800 dark:text-gray-200">
                    {metric(metrics.size_mb, 1, ' MB')}
                  </span>
                </div>
              </div>
            )}

            <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[9px] text-gray-400 dark:text-gray-500">
              <span>{activeModel.feature_dim}-dim input</span>
              <span>{activeModel.labels} classes</span>
              <span>threshold {percent(activeModel.threshold)}</span>
            </div>
          </div>

          {catalogState === 'offline' && (
            <div className="rounded-md border border-amber-200 dark:border-amber-900/60 bg-amber-50 dark:bg-amber-950/30 p-2.5 text-[10px] text-amber-800 dark:text-amber-200">
              <div className="flex items-start gap-1.5">
                <AlertTriangle className="mt-0.5 w-3.5 h-3.5 flex-shrink-0" />
                <div className="space-y-1">
                  <p className="font-medium">Model catalog is offline.</p>
                  <p className="text-amber-700 dark:text-amber-300">
                    Start{' '}
                    <code className="rounded bg-amber-100 dark:bg-amber-900/50 px-1">
                      backend-python
                    </code>{' '}
                    on port 8000 to enable the trained models. The Go stub still works.
                  </p>
                  <button
                    type="button"
                    onClick={() => void refreshCatalog()}
                    className="mt-1 inline-flex items-center gap-1 rounded border border-amber-300 dark:border-amber-800 px-1.5 py-0.5 font-medium hover:bg-amber-100 dark:hover:bg-amber-900/40"
                  >
                    <RefreshCw className="w-3 h-3" />
                    Retry
                  </button>
                </div>
              </div>
            </div>
          )}
        </section>

        <section className="px-6 py-5 flex flex-col items-center gap-3 border-b border-gray-200 dark:border-zinc-800">
          <button
            type="button"
            onClick={toggleMic}
            disabled={micDisabled}
            aria-label={captureState === 'listening' ? 'Stop recording' : 'Start recording'}
            aria-pressed={captureState === 'listening'}
            className={`w-24 h-24 rounded-full flex items-center justify-center transition-all shadow-lg ${
              captureState === 'listening'
                ? 'bg-red-600 hover:bg-red-500 text-white ring-4 ring-red-500/30'
                : captureState === 'processing'
                  ? 'bg-purple-600 text-white cursor-wait'
                  : 'bg-purple-600 hover:bg-purple-500 text-white disabled:bg-gray-300 disabled:text-gray-500 dark:disabled:bg-zinc-800 dark:disabled:text-zinc-600 disabled:shadow-none'
            }`}
          >
            {captureState === 'listening' ? (
              <Square className="w-8 h-8 fill-current" />
            ) : captureState === 'processing' ? (
              <Loader2 className="w-8 h-8 animate-spin" />
            ) : (
              <Mic className="w-8 h-8" />
            )}
          </button>

          <p className="text-xs text-center text-gray-600 dark:text-gray-400">{statusText}</p>

          {error && (
            <p className="text-[11px] text-center text-red-500 dark:text-red-400" role="alert">
              {error}
            </p>
          )}

          {notice && !error && (
            <p className="text-[11px] text-center text-amber-600 dark:text-amber-400">
              {notice}
            </p>
          )}
        </section>

        {result && (
          <section className="px-4 py-3 border-b border-gray-200 dark:border-zinc-800">
            <div className="flex items-center justify-between">
              <span className="text-[10px] font-semibold uppercase tracking-wide text-gray-400 dark:text-gray-500">
                {result.source === 'file' ? 'File result' : 'Live result'}
              </span>
              <span className="text-[9px] text-gray-400 dark:text-gray-500">
                {result.data.classifier ?? activeModel.name}
              </span>
            </div>

            <div className="mt-1 flex items-baseline justify-between gap-2">
              <span className="text-2xl font-semibold text-gray-900 dark:text-white">
                {result.data.label}
              </span>
              <span className="text-sm font-medium text-gray-500 dark:text-gray-400">
                {percent(result.data.confidence)}
              </span>
            </div>

            {result.data.action?.action && (
              <p
                className={`mt-1 text-[11px] font-medium ${
                  UNHANDLED_ACTIONS.has(result.data.action.action)
                    ? 'text-amber-600 dark:text-amber-400'
                    : 'text-purple-600 dark:text-purple-400'
                }`}
              >
                → {result.data.action.action}
                {UNHANDLED_ACTIONS.has(result.data.action.action) &&
                  ' (not wired in this build)'}
              </p>
            )}
            {result.data.reason && (
              <p className="mt-0.5 text-[10px] text-gray-400 dark:text-gray-500">
                {reasonLabel(result.data)}
              </p>
            )}

            {result.data.top_k && result.data.top_k.length > 0 && (
              <div className="mt-3 space-y-1.5">
                {result.data.top_k.slice(0, 5).map((entry, index) => (
                  <div key={`${entry.label}-${index}`}>
                    <div className="flex items-center justify-between text-[10px]">
                      <span className="text-gray-600 dark:text-gray-300">{entry.label}</span>
                      <span className="text-gray-400 dark:text-gray-500">
                        {percent(entry.confidence)}
                      </span>
                    </div>
                    <div className="mt-0.5 h-1 overflow-hidden rounded bg-gray-200 dark:bg-zinc-800">
                      <div
                        className={`h-full rounded ${
                          index === 0 ? 'bg-purple-500' : 'bg-gray-400 dark:bg-zinc-600'
                        }`}
                        style={{ width: `${Math.max(2, entry.confidence * 100)}%` }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            )}

            {(result.data.feature_ms !== undefined || result.data.inference_ms !== undefined) && (
              <div className="mt-2 flex flex-wrap gap-x-2 gap-y-0.5 text-[9px] text-gray-400 dark:text-gray-500">
                {result.data.feature_ms !== undefined && (
                  <span>{metric(result.data.feature_ms, 1, ' ms')} features</span>
                )}
                {result.data.inference_ms !== undefined && (
                  <span>{metric(result.data.inference_ms, 1, ' ms')} model</span>
                )}
                {result.data.e2e_ms !== undefined && (
                  <span>{metric(result.data.e2e_ms, 1, ' ms')} total</span>
                )}
              </div>
            )}
          </section>
        )}

        <section className="px-4 py-3 border-b border-gray-200 dark:border-zinc-800">
          <div className="flex items-center justify-between">
            <p className="text-xs font-medium text-gray-800 dark:text-gray-200">
              Voice command guide
            </p>
            <span className="text-[9px] text-gray-400 dark:text-gray-500">19 actions</span>
          </div>

          <div className="mt-2 space-y-2.5">
            {VOICE_COMMAND_GROUPS.map((group) => (
              <div key={group.title}>
                <p className="text-[9px] font-semibold uppercase tracking-wide text-gray-400 dark:text-gray-500">
                  {group.title}
                </p>
                <ul className="mt-1 space-y-1">
                  {group.commands.map((command) => (
                    <li key={command.words} className="text-[10px] leading-relaxed">
                      <div className="flex items-baseline justify-between gap-2">
                        <code className="flex-shrink-0 rounded bg-gray-100 px-1 py-0.5 font-mono text-[9px] text-gray-700 dark:bg-zinc-800 dark:text-gray-200">
                          {command.words}
                        </code>
                        <span className="text-right text-gray-500 dark:text-gray-400">
                          {command.description}
                        </span>
                      </div>
                      {command.requires && (
                        <p className="text-[9px] text-gray-400 dark:text-gray-500">
                          ↳ {command.requires}
                        </p>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>

          <div className="mt-2.5 rounded-md border border-gray-200 bg-gray-50 p-2 text-[9px] leading-relaxed text-gray-500 dark:border-zinc-800 dark:bg-zinc-900/60 dark:text-gray-400">
            <p>
              <span className="font-medium text-gray-700 dark:text-gray-300">
                Recognized, no effect in this build:
              </span>{' '}
              {RECOGNIZED_WITHOUT_EFFECT.join(', ')}. Their original UI features were removed.
            </p>
            <p className="mt-1">
              <span className="font-medium text-gray-700 dark:text-gray-300">Ignored:</span>{' '}
              {IGNORED_LABELS.join(', ')}. Actions only fire above the model&apos;s confidence
              threshold.
            </p>
          </div>
        </section>

        <section className="px-4 py-3 border-b border-gray-200 dark:border-zinc-800">
          <div className="flex items-center justify-between gap-2">
            <div>
              <p className="text-xs font-medium text-gray-800 dark:text-gray-200">
                Test a WAV clip
              </p>
              <p className="text-[10px] text-gray-500 dark:text-gray-400">
                Upload a 1 s command and run the selected model.
              </p>
            </div>
            <label
              className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-1.5 text-[10px] font-medium ${
                isStub || fileBusy
                  ? 'cursor-not-allowed border-gray-200 text-gray-400 dark:border-zinc-800 dark:text-gray-600'
                  : 'cursor-pointer border-gray-300 text-gray-600 hover:bg-gray-50 dark:border-zinc-700 dark:text-gray-300 dark:hover:bg-zinc-800'
              }`}
            >
              {fileBusy ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Upload className="w-3.5 h-3.5" />
              )}
              Upload
              <input
                type="file"
                accept="audio/*,.wav,.flac,.ogg"
                className="hidden"
                onChange={(event) => void handleFile(event)}
                disabled={isStub || fileBusy}
              />
            </label>
          </div>
          {fileError && (
            <p className="mt-2 text-[10px] text-red-500 dark:text-red-400">{fileError}</p>
          )}
        </section>
      </div>

      <div className="px-4 py-3 border-t border-gray-200 dark:border-zinc-800">
        <p className="text-[10px] uppercase tracking-wide text-gray-400 dark:text-gray-500">Try saying</p>
        <div className="mt-2 flex flex-wrap gap-1.5">
          {['go', 'stop', 'up', 'down', 'left', 'right', 'backward', 'forward', 'visual', 'one', 'two'].map(
            (word) => (
              <span
                key={word}
                className="rounded border border-gray-200 dark:border-zinc-700 px-2 py-0.5 text-[10px] text-gray-500 dark:text-gray-400"
              >
                {word}
              </span>
            )
          )}
        </div>
      </div>
    </aside>
  );
};
