import { useId, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { Section } from '../Section'
import { cx } from '../../lib/cx'
import styles from './Search.module.css'

interface SearchBoxProps<T> {
  title: string
  placeholder: string
  emptyText: string
  search: (query: string) => T[]
  keyOf: (result: T) => string
  renderResult: (result: T) => ReactNode
  onSelect: (result: T) => void
  /** Also works as a dropdown: opens on click or focus, before any typing. */
  browse?: boolean
}

/** Typeahead: arrow keys, Enter and Escape work, as do mouse and touch. */
export function SearchBox<T>({
  title, placeholder, emptyText, search, keyOf, renderResult, onSelect, browse = false,
}: SearchBoxProps<T>) {
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const listboxId = useId()
  const inputRef = useRef<HTMLInputElement>(null)

  const [browsing, setBrowsing] = useState(false)
  const open = browsing || (!browse && query.trim().length > 0)
  const results = open ? search(query) : []

  function reset(): void {
    setQuery('')
    setActiveIndex(0)
    setBrowsing(false)
  }

  function select(result: T): void {
    onSelect(result)
    reset()
    inputRef.current?.blur()
  }

  function moveTo(index: number): void {
    setActiveIndex(index)
    document.getElementById(`${listboxId}-${index}`)?.scrollIntoView?.({ block: 'nearest' })
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>): void {
    if (browse && !open && event.key === 'ArrowDown') {
      event.preventDefault()
      return setBrowsing(true)
    }
    if (event.key === 'Escape') return reset()
    if (!open || results.length === 0) return
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      moveTo(Math.min(activeIndex + 1, results.length - 1))
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      moveTo(Math.max(activeIndex - 1, 0))
    } else if (event.key === 'Enter') {
      event.preventDefault()
      const result = results[activeIndex]
      if (result !== undefined) select(result)
    }
  }

  return (
    <Section title={title} className={styles.section}>
      <input
        ref={inputRef}
        type="text"
        role="combobox"
        aria-expanded={open}
        aria-controls={listboxId}
        aria-autocomplete="list"
        aria-label={placeholder}
        aria-activedescendant={results.length > 0 ? `${listboxId}-${activeIndex}` : undefined}
        className={cx(styles.input, browse && styles.dropdown)}
        placeholder={placeholder}
        value={query}
        onChange={(event) => {
          setQuery(event.target.value)
          setActiveIndex(0)
          setBrowsing(browse)
        }}
        onClick={() => setBrowsing(browse)}
        onFocus={() => setBrowsing(browse)}
        onBlur={() => setBrowsing(false)}
        onKeyDown={handleKeyDown}
      />
      {open && (
        <ul
          // A new list for each query, so it starts at the top.
          key={query}
          id={listboxId}
          role="listbox"
          className={styles.results}
          // Keeps focus in the input, so dragging the scrollbar doesn't close the list.
          onMouseDown={(event) => event.preventDefault()}
        >
          {results.length === 0 && <li className={styles.empty}>{emptyText}</li>}
          {results.map((result, index) => (
            <li
              key={keyOf(result)}
              id={`${listboxId}-${index}`}
              role="option"
              aria-selected={index === activeIndex}
              className={index === activeIndex ? styles.resultActive : styles.result}
              onMouseEnter={() => setActiveIndex(index)}
              // onMouseDown, not onClick -- fires before the input's own
              // blur, so the selection isn't lost to blur closing the
              // list first.
              onMouseDown={(event) => {
                event.preventDefault()
                select(result)
              }}
            >
              {renderResult(result)}
            </li>
          ))}
        </ul>
      )}
    </Section>
  )
}
