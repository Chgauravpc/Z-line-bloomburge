import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

/**
 * Renders an LLM answer as markdown.
 *
 * Both copilots return markdown -- bold figures, numbered lists of required inputs, and
 * tables of assumptions -- and both consoles used to print it as plain text inside
 * `whitespace-pre-wrap`. So `**4.70 %**` reached the user as literal asterisks, and a table
 * of DCF assumptions arrived as a wall of pipes. The React rewrite dropped the `mdToHtml`
 * the old index.html had; this puts it back.
 *
 * **No raw HTML, ever.** react-markdown escapes HTML in the source unless you add
 * rehype-raw, and that is deliberately not installed: this text comes from a model, which
 * makes `<img onerror=...>` an injection vector rather than a formatting choice. The
 * project's standing rule -- LLM output is rendered as text nodes, never innerHTML -- holds
 * here, and it holds structurally rather than by review.
 */

/** Links are the one element that can act on the reader, so they get their own rules. */
function SafeLink({ href, children }: { href?: string; children?: React.ReactNode }) {
  const safe = href && /^https?:\/\//i.test(href);
  if (!safe) {
    // javascript:, data:, and relative URLs a model invented -- show the text, drop the link.
    return <span>{children}</span>;
  }
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer nofollow"
      className="text-primary underline underline-offset-2 hover:opacity-80"
    >
      {children}
    </a>
  );
}

export function Markdown({ children }: { children: string }) {
  return (
    <div className="markdown-body space-y-2">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: SafeLink,
          p: ({ children }) => <p className="leading-relaxed">{children}</p>,
          strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
          ul: ({ children }) => <ul className="list-disc space-y-1 pl-4">{children}</ul>,
          ol: ({ children }) => <ol className="list-decimal space-y-1 pl-4">{children}</ol>,
          li: ({ children }) => <li className="leading-relaxed">{children}</li>,
          h1: ({ children }) => <h3 className="text-[13px] font-semibold">{children}</h3>,
          h2: ({ children }) => <h3 className="text-[13px] font-semibold">{children}</h3>,
          h3: ({ children }) => <h3 className="text-[13px] font-semibold">{children}</h3>,
          code: ({ children }) => (
            <code className="mono rounded bg-surface px-1 py-0.5 text-[12px]">{children}</code>
          ),
          pre: ({ children }) => (
            // Code blocks are the one thing that legitimately runs wide -- let them scroll
            // rather than forcing the console to.
            <pre className="mono overflow-x-auto rounded-md border border-hairline bg-surface p-2 text-[12px]">
              {children}
            </pre>
          ),
          blockquote: ({ children }) => (
            <blockquote className="border-l-2 border-hairline pl-2 text-muted-foreground">
              {children}
            </blockquote>
          ),
          // Tables come up constantly in the modeling copilot (assumption lists, period
          // columns), which is why remark-gfm is here at all.
          table: ({ children }) => (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-[12px]">{children}</table>
            </div>
          ),
          th: ({ children }) => (
            <th className="border border-hairline px-2 py-1 text-left font-semibold">{children}</th>
          ),
          td: ({ children }) => (
            <td className="border border-hairline px-2 py-1 align-top">{children}</td>
          ),
          hr: () => <hr className="border-hairline" />,
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
