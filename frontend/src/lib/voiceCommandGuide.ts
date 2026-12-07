export interface VoiceCommandDoc {
  /** The spoken keyword(s), e.g. "go" or "zero … nine". */
  words: string;
  /** What the editor does when the command fires. */
  description: string;
  /** Optional requirement shown as a small note. */
  requires?: string;
}

export interface VoiceCommandGroup {
  title: string;
  commands: VoiceCommandDoc[];
}

/**
 * Commands wired to the editor in this build. Kept in sync with
 * services/command_map.json (mapping) and page.tsx handleVoiceAction (UI).
 */
export const VOICE_COMMAND_GROUPS: VoiceCommandGroup[] = [
  {
    title: 'Run & stop',
    commands: [
      {
        words: 'go',
        description: 'Run the active file (same as the Run button).',
        requires: 'Needs an open file',
      },
      {
        words: 'stop',
        description: 'Send Ctrl+C to the terminal.',
        requires: 'Writes ^C only',
      },
    ],
  },
  {
    title: 'Navigate',
    commands: [
      { words: 'up / down', description: 'Scroll the editor up or down.' },
      { words: 'left / right', description: 'Switch to the previous or next tab.' },
      {
        words: 'zero … nine',
        description: 'Jump to a tab by index (0 = first tab).',
        requires: 'Needs open tabs',
      },
    ],
  },
  {
    title: 'Edit & view',
    commands: [
      { words: 'backward / forward', description: 'Undo or redo the last edit.' },
      { words: 'visual', description: 'Toggle the light / dark theme.' },
    ],
  },
];

/** Recognised by the model but not wired to any UI in this build. */
export const RECOGNIZED_WITHOUT_EFFECT = [
  'yes',
  'no',
  'on',
  'off',
  'learn',
  'follow',
] as const;

/** Action ids from command_map.json that the editor does not handle yet. */
export const UNHANDLED_ACTIONS: ReadonlySet<string> = new Set([
  'confirm',
  'cancel',
  'toggle_focus_mode',
  'toggle_task_chunking',
  'toggle_chat_panel',
]);

/** Classes the model deliberately ignores. */
export const IGNORED_LABELS = ['silence', 'unknown'] as const;
