import MarkdownIt from 'markdown-it'

const markdown = new MarkdownIt({ html: false, linkify: true, breaks: true })

// Model-provided images must not trigger requests to remote servers.
markdown.disable('image')

markdown.renderer.rules.link_open = (tokens, index, options, _env, renderer) => {
  tokens[index]!.attrSet('target', '_blank')
  tokens[index]!.attrSet('rel', 'noopener noreferrer')
  return renderer.renderToken(tokens, index, options)
}

for (const rule of ['fence', 'code_block']) {
  const render = markdown.renderer.rules[rule]!
  markdown.renderer.rules[rule] = (...args) => render(...args).replace(
    '<pre>', '<pre tabindex="0" aria-label="Code block">',
  )
}

markdown.renderer.rules.table_open = () => (
  '<div class="markdown-table" tabindex="0" role="region" aria-label="Table"><table>\n'
)
markdown.renderer.rules.table_close = () => '</table></div>\n'

export function renderMarkdown(content: string): string {
  return markdown.render(content).trim()
}
