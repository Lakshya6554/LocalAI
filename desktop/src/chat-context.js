const RECENT_TURNS = 4;
export const MAX_FILES = 5;

function clip(text, limit) {
  return [...text.toWellFormed()].slice(0, limit).join('');
}

export function chatContext(messages, selectedFiles) {
  const turns = [];
  for (let index = 0; index < messages.length; index += 1) {
    const user = messages[index];
    if (user.role !== 'user') continue;
    const reply = messages[index + 1];
    const answer = reply?.role === 'assistant' && !reply.pending && !reply.error ? reply : null;
    turns.push({ user, answer });
  }
  const recent = turns.slice(-RECENT_TURNS);
  const older = turns.slice(0, -RECENT_TURNS);
  const citedFiles = (answer) => [...new Set(answer?.sources?.map((source) => source.path) ?? [])].slice(0, MAX_FILES);
  const olderCited = older.findLast(({ answer }) => answer?.sources?.length)?.answer;
  return {
    turns: recent.map(({ user, answer }) => ({
      question: clip(user.text, 600),
      answer: clip(answer?.text ?? '', 600),
      citedFiles: citedFiles(answer),
    })),
    earlierTopics: older.slice(-RECENT_TURNS).map(({ user }) => clip(user.text.trim(), 160)),
    earlierCitedFiles: citedFiles(olderCited),
    selectedFiles: selectedFiles.slice(0, MAX_FILES),
  };
}
