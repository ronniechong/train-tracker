import { Toggle } from '../Toggle'
import { Tabs, type TabDef } from '../Tabs'
import { trackEvent } from '../../lib/analytics'
import type { Theme } from '../../hooks/useTheme'
import styles from './Header.module.css'

interface HeaderProps {
  theme: Theme
  onThemeChange: (theme: Theme) => void
  /** Metro|V/Line nav switcher (gated behind the `train-vline` flag by
   * both call sites, App.tsx and VlinePage.tsx) -- omitted entirely
   * renders the header exactly as it did before this existed. */
  tabs?: TabDef[]
  activeTabId?: string
  tagline?: string
}

// Theme state itself lives in App.tsx, not a local useTheme() call here --
// the map's own basemap needs the same value, and two independent hook
// instances would each keep their own unsynced local state.
export function Header({ theme, onThemeChange, tabs, activeTabId, tagline = 'Tracking trains, almost real-time 😅' }: HeaderProps) {
  return (
    <header className={styles.header}>
      <div className={styles.titleRow}>
        <img src={`${import.meta.env.BASE_URL}favicon.svg`} alt="" width={28} height={28} />
        <h1 className={styles.title}>Melbourne Train Tracker</h1>
      </div>
      <div className={styles.taglineRow}>
        <p className={styles.tagline}>{tagline}</p>
        {/* A plain wrapper doesn't make Toggle's checkbox clickable -- its
            input is intentionally zero-size (Toggle.module.css), relying
            on a real <label> ancestor for the browser's native implicit
            label-association click behaviour. Every other Toggle usage
            (Legend.tsx, StatusPanel.tsx) already wraps it in a <label>;
            this one needs to too, found live via a test click that
            couldn't hit the input at all. */}
        <label className={styles.themeToggle}>
          <Toggle
            checked={theme === 'dark'}
            onChange={(checked) => {
              trackEvent('toggle-theme', checked ? 'dark' : 'light')
              onThemeChange(checked ? 'dark' : 'light')
            }}
            aria-label="Dark mode"
            icon={theme === 'dark' ? '🌙' : '☀️'}
          />
        </label>
      </div>
      {tabs && tabs.length > 0 && (
        <div className={styles.navTabs}>
          <Tabs tabs={tabs} activeId={activeTabId ?? ''} onChange={() => {}} variant="nav" />
        </div>
      )}
    </header>
  )
}
