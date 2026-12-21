import { defineConfig } from 'vitepress'

// 站点导航里「文档」区的顺序；与 scripts/sync-docs.py 的 NAV 保持一致（同步脚本会核对这些文件都在）
const DOCS = [
  { text: '安装', link: '/docs/install' },
  { text: '常见问题', link: '/docs/faq' },
  { text: '按现象排错', link: '/docs/troubleshooting' },
  { text: '模型端点', link: '/docs/llm' },
  { text: '任务书与预算', link: '/docs/tasks' },
  { text: '数据与文件管理', link: '/docs/data' },
  { text: '配置参考', link: '/docs/configuration' },
  { text: 'HTTP 接口参考', link: '/docs/api' },
  { text: '部署（Docker / 云主机）', link: '/docs/deploy' },
  { text: '开源金融工具与许可证', link: '/docs/libraries' },
  { text: '多品种研究', link: '/docs/multi-asset' },
  { text: '自定义工具', link: '/docs/custom-tools' },
  { text: '作为 MCP 服务', link: '/docs/mcp' },
  { text: '研究基准', link: '/docs/bench' },
  { text: '兼容性', link: '/docs/compatibility' },
  { text: 'finhack 环境', link: '/docs/finhack-environment' },
  { text: '工具接入约定', link: '/docs/tool-integration' },
  { text: '维护者指南', link: '/docs/maintainers' },
]

// 英文文档区（docs/en/，目前译了上手三篇）；顺序与 scripts/sync-docs.py 的 NAV_EN 一致。
// 没有英文版的文档在侧栏里如实标出是中文。
const DOCS_EN = [
  { text: 'Install and troubleshoot', link: '/en/install' },
  { text: 'Model endpoint', link: '/en/llm' },
  { text: 'Give it a task', link: '/en/tasks' },
  {
    text: 'More documentation (中文)',
    items: [
      { text: '部署（Docker / 云主机）', link: '/docs/deploy' },
      { text: '开源金融工具与许可证', link: '/docs/libraries' },
      { text: '多品种研究', link: '/docs/multi-asset' },
      { text: '自定义工具', link: '/docs/custom-tools' },
      { text: '作为 MCP 服务', link: '/docs/mcp' },
      { text: '研究基准', link: '/docs/bench' },
      { text: '兼容性', link: '/docs/compatibility' },
    ],
  },
]

const GITHUB = 'https://github.com/woldy/quantman'

// quantman.cn 部署在中国内地主机上，按备案要求在页脚标出备案号并指向工信部的备案系统
const ICP =
  '<a href="https://beian.miit.gov.cn/" target="_blank" rel="noopener noreferrer">京ICP备2023035860号-7</a>'

export default defineConfig({
  title: 'QuantMan',
  titleTemplate: ':title · QuantMan 量化研究智能体',
  description:
    '开源的量化研究智能体：给它一个投研任务，它交回一份可核查的研报。研究员自己查数据、写脚本、做回测，独立复核之后由确定性门禁裁决。',
  lang: 'zh-CN',
  head: [
    ['link', { rel: 'icon', type: 'image/svg+xml', href: '/logo.svg' }],
    ['meta', { property: 'og:type', content: 'website' }],
    ['meta', { property: 'og:site_name', content: 'QuantMan' }],
    ['meta', { property: 'og:image', content: 'https://quantman.cn/assets/screenshots/overview.jpg' }],
    ['meta', { name: 'twitter:card', content: 'summary_large_image' }],
  ],
  lastUpdated: true,
  cleanUrls: true,
  metaChunk: true,
  sitemap: { hostname: 'https://quantman.cn' },
  themeConfig: {
    // 文档区中英不一一对应（英文目前只有上手三篇，且在 /en/<名> 而不是 /en/docs/<名>）：语言切换不按路径对应
    // （否则在 /docs/… 上点「English」会指到不存在的 /en/docs/…），一律切到对方语言的首页，锚点保留
    i18nRouting: false,
    logo: '/logo.svg',
    nav: [
      { text: '它能做什么', link: '/#features', activeMatch: /^\/$/ },
      { text: '怎么工作', link: '/#how-it-works' },
      { text: '快速开始', link: '/#quickstart' },
      { text: '文档', link: '/docs/install', activeMatch: '^/docs/' },
      { text: '路线图', link: `${GITHUB}/blob/main/ROADMAP.md` },
      { text: '更新日志', link: `${GITHUB}/blob/main/CHANGELOG.md` },
    ],
    sidebar: { '/docs/': [{ text: '文档', items: DOCS }] },
    // 站点是中文的：搜索框与 404 页的文案也要是中文（默认主题这两处不带中文）
    search: {
      provider: 'local',
      options: {
        translations: {
          button: { buttonText: '搜索文档', buttonAriaLabel: '搜索文档' },
          modal: {
            noResultsText: '没有找到相关结果',
            resetButtonTitle: '清除查询条件',
            footer: { selectText: '选择', navigateText: '切换', closeText: '关闭' },
          },
        },
      },
    },
    notFound: {
      title: '页面不存在',
      quote: '这个地址没有对应的页面。可能是链接写错了，或者内容已经换了位置。',
      linkLabel: '回到首页',
      linkText: '回到首页',
    },
    outline: { level: [2, 3], label: '本页目录' },
    docFooter: { prev: '上一篇', next: '下一篇' },
    lastUpdatedText: '最近更新',
    returnToTopLabel: '回到顶部',
    sidebarMenuLabel: '文档导航',
    darkModeSwitchLabel: '主题',
    lightModeSwitchTitle: '切换到浅色模式',
    darkModeSwitchTitle: '切换到深色模式',
    socialLinks: [
      { icon: 'github', link: GITHUB },
      { icon: { svg: '<svg viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg"><path d="M12 2.5 21.5 7v10L12 21.5 2.5 17V7L12 2.5Zm0 2.3L4.7 8.2 12 11.6l7.3-3.4L12 4.8ZM4.5 9.8v6l6.5 3V13l-6.5-3.2Zm8.5 9 6.5-3v-6L13 13v5.8Z" fill="currentColor"/></svg>' }, link: '/docs/mcp', ariaLabel: 'MCP' },
    ],
    footer: {
      message: `GPL-3.0-or-later · 研究工具，不构成投资建议 · <a href="/docs/compatibility">依赖与许可证</a> · ${ICP}`,
      copyright: '© 2026 QuantMan 贡献者 · <a href="https://github.com/woldy/quantman/blob/main/SECURITY.md">安全</a>',
    },
  },
  locales: {
    root: { label: '简体中文', lang: 'zh-CN', link: '/' },
    en: {
      label: 'English',
      lang: 'en-US',
      link: '/en/',
      themeConfig: {
        nav: [
          { text: 'Features', link: '/en/#features', activeMatch: /^\/en\/$/ },
          { text: 'How it works', link: '/en/#how-it-works' },
          { text: 'Quick start', link: '/en/#quickstart' },
          { text: 'Documentation', link: '/en/install', activeMatch: '^/en/(?!$)' },
          { text: 'Docs (中文)', link: '/docs/install' },
          { text: 'Roadmap', link: `${GITHUB}/blob/main/ROADMAP.md` },
          { text: 'Changelog', link: `${GITHUB}/blob/main/CHANGELOG.md` },
        ],
        outline: { level: [2, 3], label: 'On this page' },
        sidebar: { '/en/': [{ text: 'Documentation', items: DOCS_EN }] },
        docFooter: { prev: 'Previous', next: 'Next' },
        lastUpdatedText: 'Last updated',
        returnToTopLabel: 'Back to top',
        sidebarMenuLabel: 'Docs',
        darkModeSwitchLabel: 'Theme',
        lightModeSwitchTitle: 'Switch to light theme',
        darkModeSwitchTitle: 'Switch to dark theme',
        footer: {
          message: `GPL-3.0-or-later · A research tool, not investment advice · ${ICP}`,
          copyright: '© 2026 QuantMan contributors · <a href="https://github.com/woldy/quantman/blob/main/SECURITY.md">Security</a>',
        },
      },
    },
  },
})
