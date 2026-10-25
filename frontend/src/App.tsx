import { useEffect, useState } from 'react';
import { Header, SettingsPanel, ChatContainer, QueryInput } from './components';
import { useSettings } from './hooks/useSettings';
import { useServerInfo } from './hooks/useServerInfo';
import { useStreamingQuestion } from './hooks/useStreamingQuestion';

function App() {
  const [settingsOpen, setSettingsOpen] = useState(false);
  // Once a ruling exists, the next question follows up on it unless the user
  // dismisses the follow-up chip. The choice is per question: it resets on send.
  const [detached, setDetached] = useState(false);
  const { settings, updateSetting, resetSettings } = useSettings();
  const { state, askQuestion, abort, clearChat } = useStreamingQuestion();
  const server = useServerInfo();

  // A saved model this server does not offer falls back to the first it does.
  useEffect(() => {
    if (!server.allowed_models.includes(settings.model)) {
      updateSetting('model', server.allowed_models[0]);
    }
  }, [server.allowed_models, settings.model, updateSetting]);

  const handleSubmit = (question: string) => {
    askQuestion(question, settings, !detached);
    setDetached(false);
  };

  // The question that started the current conversation: the last user message
  // that was not itself a follow-up. Shown in the follow-up chip.
  const followUpSubject =
    state.conversation === null
      ? null
      : [...state.messages].reverse().find((m) => m.role === 'user' && !m.isFollowUp)?.content ?? null;

  return (
    <div className="flex flex-col h-screen bg-gray-50">
      <Header onSettingsClick={() => setSettingsOpen(true)} />

      <ChatContainer state={state} showReasoning={settings.show_reasoning} showTranscript={settings.show_transcript} />

      <QueryInput
        onSubmit={handleSubmit}
        isLoading={state.isStreaming}
        onAbort={abort}
        mode={settings.mode}
        onModeChange={(mode) => updateSetting('mode', mode)}
        followUpSubject={followUpSubject}
        detached={detached}
        onDetach={() => setDetached(true)}
      />

      <SettingsPanel
        isOpen={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        settings={settings}
        onUpdateSetting={updateSetting}
        onReset={resetSettings}
        allowedModels={server.allowed_models}
        userEmail={server.email}
      />

      {/* Clear chat button (only show when there are messages) */}
      {state.messages.length > 0 && !state.isStreaming && (
        <button
          onClick={clearChat}
          className="fixed bottom-24 right-4 p-2 bg-white border border-gray-200 rounded-full shadow-lg hover:bg-gray-50 transition-colors"
          aria-label="Clear chat"
          title="Clear chat"
        >
          <svg
            xmlns="http://www.w3.org/2000/svg"
            fill="none"
            viewBox="0 0 24 24"
            strokeWidth={1.5}
            stroke="currentColor"
            className="w-5 h-5 text-gray-600"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              d="M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 01-2.244 2.077H8.084a2.25 2.25 0 01-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 00-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 013.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 00-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 00-7.5 0"
            />
          </svg>
        </button>
      )}
    </div>
  );
}

export default App;
