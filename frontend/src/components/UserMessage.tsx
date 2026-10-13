interface UserMessageProps {
  content: string;
  startsConversation?: boolean; // a new question after earlier rulings, not a follow-up
}

export function UserMessage({ content, startsConversation }: UserMessageProps) {
  return (
    <>
      {startsConversation && (
        <div className="flex items-center gap-3 my-6 text-xs text-gray-400 uppercase tracking-wide">
          <div className="flex-1 border-t border-gray-200" />
          New question
          <div className="flex-1 border-t border-gray-200" />
        </div>
      )}
      <div className="flex justify-end mb-4">
        <div className="max-w-[80%] bg-primary-600 text-white rounded-2xl rounded-br-md px-4 py-3">
          <p className="whitespace-pre-wrap">{content}</p>
        </div>
      </div>
    </>
  );
}
