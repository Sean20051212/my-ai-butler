import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

// Assistant replies render as GitHub-flavoured Markdown. Raw HTML in the text is
// not rendered (react-markdown's default), so model output can't inject markup.
// Links open in a new window, which Electron hands to the system browser.
export default function Markdown({ text }: { text: string }) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={{
        a: ({ node: _node, ...props }) => <a {...props} target="_blank" rel="noreferrer" />,
      }}
    >
      {text}
    </ReactMarkdown>
  );
}
