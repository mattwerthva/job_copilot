// Renders a Granola AI summary, which is markdown (`ai_summary` stores
// `summary_markdown` — headings and bullets, not flat text).
//
// Why a component map instead of @tailwindcss/typography: Tailwind v4's reset
// strips list markers and heading sizes, so markdown renders as an
// undifferentiated wall without *something*. `prose` would be a second
// dependency styling for article-length copy; these summaries live inside
// cards, a few hundred words, next to other card text. Mapping the handful of
// elements Granola actually emits keeps them visually subordinate to the card's
// own title rather than shouting over it.
//
// react-markdown does not render raw HTML unless explicitly enabled, so
// untrusted summary text cannot inject markup here.

import ReactMarkdown, { type Components } from "react-markdown";

const components: Components = {
  // Granola's `# Heading` is a *section label* inside a summary, not a page
  // title — render every level at the same modest weight.
  h1: ({ children }) => <p className="mt-3 font-semibold first:mt-0">{children}</p>,
  h2: ({ children }) => <p className="mt-3 font-semibold first:mt-0">{children}</p>,
  h3: ({ children }) => <p className="mt-3 font-semibold first:mt-0">{children}</p>,
  h4: ({ children }) => <p className="mt-3 font-semibold first:mt-0">{children}</p>,
  h5: ({ children }) => <p className="mt-3 font-semibold first:mt-0">{children}</p>,
  h6: ({ children }) => <p className="mt-3 font-semibold first:mt-0">{children}</p>,
  p: ({ children }) => <p className="mt-2 first:mt-0">{children}</p>,
  ul: ({ children }) => <ul className="mt-2 list-disc space-y-1 pl-5 first:mt-0">{children}</ul>,
  ol: ({ children }) => <ol className="mt-2 list-decimal space-y-1 pl-5 first:mt-0">{children}</ol>,
  li: ({ children }) => <li className="pl-0.5">{children}</li>,
  strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
  em: ({ children }) => <em className="italic">{children}</em>,
  code: ({ children }) => (
    <code className="rounded bg-slate-100 px-1 py-0.5 text-[0.85em]">{children}</code>
  ),
  a: ({ href, children }) => (
    <a
      href={href}
      target="_blank"
      rel="noreferrer noopener"
      className="text-slate-900 underline underline-offset-2"
    >
      {children}
    </a>
  ),
  blockquote: ({ children }) => (
    <blockquote className="mt-2 border-l-2 border-slate-200 pl-3 text-slate-600">
      {children}
    </blockquote>
  ),
  hr: () => <hr className="my-3 border-slate-200" />,
};

export default function Markdown({ children }: { children: string }) {
  return <ReactMarkdown components={components}>{children}</ReactMarkdown>;
}
