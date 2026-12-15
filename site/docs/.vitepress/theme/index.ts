import DefaultTheme from 'vitepress/theme'
import type { Theme } from 'vitepress'
import { h } from 'vue'
import './custom.css'

// 默认主题 + 站点自己的品牌色；首页的版式都在 custom.css 与 index.md 的 <style> 里
const theme: Theme = {
  ...DefaultTheme,
  Layout: () => h(DefaultTheme.Layout, null, {}),
}

export default theme
