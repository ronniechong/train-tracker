import { useId, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { Section } from '../Section'
import styles from './Search.module.css'

interface SearchBoxProps<T> {
  title: string
  placeholder: string
  emptyText: string
  search: (query: string) => T[]
  keyOf: (result: T) => string
  renderResult: (result: T) => ReactNode
  onSelect: (result: T) => void
}

/** Typeahead: arrow keys, Enter and Escape work, as do mouse and touch. */
export function SearchBox<T>({
  title, placeholder, emptyText, search, keyOf, renderResult, onSelect,
}: SearchBoxProps<T>) {
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const listboxId = useId()
  const inputRef = useRef<HTMLInputElement>(null)

  const open = query.trim().length > 0
  const results = open ? search(query) : []

  function reset(): void {
    setQuery('')
    setActiveIndex(0)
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
    } else if (event.key === 'Escape') {
      reset()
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
        className={styles.input}
        placeholder={placeholder}
        value={query}
        onChange={(event) => {
          setQuery(event.target.value)
          setActiveIndex(0)
        }}
        onKeyDown={handleKeyDown}
      />
      {open && (
        <ul id={listboxId} role="listbox" className={styles.results}>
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
