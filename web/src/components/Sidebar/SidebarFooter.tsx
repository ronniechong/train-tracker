import { Section } from '../Section'
import { useAttribution } from '../../hooks/useAttribution'
import styles from './Sidebar.module.css'

const PTV_URL = 'https://transport.vic.gov.au/'
const GITHUB_URL = 'https://github.com/ronniechong/train-tracker'

export function SidebarFooter() {
  const attribution = useAttribution()
  return (
    <Section as="footer" className={styles.footer}>
      {attribution && (
        <p className={styles.attribution}>
          Data: {attribution.source}, licensed{' '}
          <a
            href={attribution.license_url}
            target="_blank"
            rel="noopener noreferrer"
            data-goatcounter-click="click-license-link"
          >
            {attribution.license}
          </a>
          . {attribution.note}
        </p>
      )}
      <p className={styles.disclaimer}>
        Experimental project, not an official transport information source. For live departures
        and disruptions, use the{' '}
        <a href={PTV_URL} target="_blank" rel="noopener noreferrer" data-goatcounter-click="click-ptv-link">
          official PTV website
        </a>
        .
      </p>
      <p className={styles.githubLine}>
        <a href={GITHUB_URL} target="_blank" rel="noopener noreferrer" data-goatcounter-click="click-github-link">
          View source on GitHub
        </a>
      </p>
    </Section>
  )
}
