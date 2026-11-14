import MarkdownIt from 'markdown-it'

const markdown = new MarkdownIt({ html: false, linkify: true, breaks: true })

// Model-provided images must not trigger requests to remote servers.
markdown.disable('image')

markdown.renderer.rules.link_open = (tokens, index, options, _env, renderer) => {
  tokens[index]!.attrSet('target', '_blank')
  tokens[index]!.attrSet('rel', 'noopener noreferrer')
  return renderer.renderToken(tokens, index, options)
}

const codeCopyButton = `
  <button
    class="code-copy-button" type="button" data-code-copy
    aria-label="Copy code" title="Copy code"
  >
    <svg
      class="code-copy-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"
    >
      <rect x="8" y="8" width="12" height="12" rx="2"/>
      <path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3"/>
    </svg>
    <svg
      class="code-copied-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"
    >
      <path d="m5 12 4 4L19 6"/>
    </svg>
  </button>
`.replace(/>\s+</g, '><').trim()

for (const ruleName of ['fence', 'code_block']) {
  const renderCodeBlock = markdown.renderer.rules[ruleName]!
  markdown.renderer.rules[ruleName] = (...args) => {
    const codeBlock = renderCodeBlock(...args).replace('<pre>', '<pre tabindex="0" aria-label="Code block">')
    return `<div class="code-block-wrapper">${codeCopyButton}${codeBlock}</div>`
  }
}

markdown.renderer.rules.table_open = () => (
  '<div class="markdown-table" tabindex="0" role="region" aria-label="Table"><table>\n'
)
markdown.renderer.rules.table_close = () => '</table></div>\n'

export function renderMarkdown(content: string): string {
  return markdown.render(content).trim()
}
