'use client';

import { Check, ChevronDown } from 'lucide-react';
import { useEffect, useId, useMemo, useRef, useState } from 'react';
import {
  SelectEmpty,
  SelectFooter,
  SelectList,
  SelectOption,
  SelectPopoverPanel,
  SelectSearchInput,
  SelectTrigger,
  selectClearButtonClass,
  selectDoneButtonClass,
  useSelectPopover,
} from '@/components/ui/SelectPopover';

/** Rendered rows; past this the list asks the visitor to type instead. */
const MAX_ROWS = 100;
const optionCollator = new Intl.Collator();

interface MultiSelectProps {
  readonly options: string[];
  readonly selected: string[];
  readonly onChange: (selected: string[]) => void;
  readonly placeholder: string;
  readonly labelMap?: Record<string, string>;
  readonly disabled?: boolean;
  readonly loading?: boolean;
}

export default function MultiSelect({
  options,
  selected,
  onChange,
  placeholder,
  labelMap,
  disabled = false,
  loading = false,
}: MultiSelectProps) {
  const [isOpen, setIsOpen] = useState(false);
  const [hasOpened, setHasOpened] = useState(false);
  const [search, setSearch] = useState('');
  const triggerRef = useRef<HTMLButtonElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const listboxId = useId();
  const hintId = useId();
  const ref = useSelectPopover({
    isOpen,
    onOpenChange: setIsOpen,
    initialFocusRef: searchInputRef,
    triggerRef,
  });

  if (isOpen && !hasOpened) {
    setHasOpened(true);
  }

  const getLabel = (option: string) => labelMap?.[option] || option;

  // Sorted lazily on first open and apart from the filter below: with ~9,000
  // companies the sort is too slow to run while closed or on every keystroke.
  const sortedOptions = useMemo(() => {
    if (!hasOpened) return [];
    const label = (option: string) => labelMap?.[option] || option;
    return [...options].sort((a, b) => optionCollator.compare(label(a), label(b)));
  }, [hasOpened, options, labelMap]);

  const { rows, matchCount } = useMemo(() => {
    if (!isOpen) return { rows: [] as string[], matchCount: 0 };
    const query = search.toLowerCase();
    const matching = sortedOptions.filter((option) =>
      (labelMap?.[option] || option).toLowerCase().includes(query)
    );
    const selectedSet = new Set(selected);
    const checked = matching.filter((option) => selectedSet.has(option));
    const unchecked = matching.filter((option) => !selectedSet.has(option));
    // Selected rows always render, so they can be removed; the rest fill up.
    return {
      rows: [...checked, ...unchecked.slice(0, Math.max(0, MAX_ROWS - checked.length))],
      matchCount: matching.length,
    };
  }, [isOpen, sortedOptions, labelMap, search, selected]);
  const isTruncated = rows.length < matchCount;

  // A deselected row can fall outside the cap and unmount. If the keyboard was
  // on it, continue from the search field instead of losing the focus.
  const toggledRowRef = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    if (toggledRowRef.current?.isConnected === false) searchInputRef.current?.focus();
    toggledRowRef.current = null;
  }, [rows]);

  const selectedPreview = selected.slice(0, 2);
  const hiddenSelectedCount = Math.max(0, selected.length - selectedPreview.length);

  const toggleOption = (option: string) => {
    if (selected.includes(option)) {
      onChange(selected.filter((item) => item !== option));
    } else {
      onChange([...selected, option]);
    }
  };

  return (
    <div ref={ref} className="relative">
      <SelectTrigger
        ref={triggerRef}
        onClick={() => !disabled && setIsOpen(!isOpen)}
        disabled={disabled}
        className="flex-wrap gap-1 disabled:cursor-not-allowed"
        aria-expanded={isOpen}
        aria-haspopup="menu"
        aria-controls={listboxId}
        aria-label={placeholder}
      >
        {selected.length === 0 ? (
          <span className="text-foreground-muted">{placeholder}</span>
        ) : (
          selectedPreview.map((item) => (
            <span
              key={item}
              className="bg-surface-subtle text-foreground-secondary inline-flex items-center rounded px-2 py-0.5 text-xs"
            >
              {getLabel(item)}
            </span>
          ))
        )}
        {hiddenSelectedCount > 0 && (
          <span className="bg-surface-subtle text-foreground-secondary inline-flex items-center rounded px-2 py-0.5 text-xs">
            +{hiddenSelectedCount} more
          </span>
        )}
        <ChevronDown
          size={16}
          className={`text-foreground-muted ml-auto transition-transform ${isOpen ? 'rotate-180' : ''}`}
        />
      </SelectTrigger>

      {isOpen && (
        <SelectPopoverPanel>
          <div className="p-2">
            <SelectSearchInput
              ref={searchInputRef}
              placeholder="Search..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              onClick={(e) => e.stopPropagation()}
              aria-describedby={isTruncated ? hintId : undefined}
            />
          </div>
          <SelectList id={listboxId} className="max-h-52" role="menu" aria-label={placeholder}>
            {rows.length === 0 ? (
              <SelectEmpty>{loading ? 'Loading...' : 'No results found'}</SelectEmpty>
            ) : (
              rows.map((option) => (
                <SelectOption
                  key={option}
                  selected={selected.includes(option)}
                  selectionMode="multiple"
                  onClick={(e) => {
                    // detail is 0 for a key press, so a tap never opens the keyboard.
                    toggledRowRef.current = e.detail === 0 ? e.currentTarget : null;
                    toggleOption(option);
                  }}
                >
                  <span>{getLabel(option)}</span>
                  {selected.includes(option) && <Check size={16} className="text-accent" />}
                </SelectOption>
              ))
            )}
          </SelectList>
          {/* Outside the menu, which may only contain menu items. */}
          <p id={hintId} role="status" className="text-foreground-muted px-3 text-xs">
            {isTruncated && (
              <span className="block py-2">
                Showing {rows.length} of {matchCount.toLocaleString('en-US')}. Keep typing to narrow
                the list.
              </span>
            )}
          </p>
          <SelectFooter>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onChange([]);
              }}
              disabled={selected.length === 0}
              className={selectClearButtonClass}
            >
              Clear
            </button>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setIsOpen(false);
              }}
              className={selectDoneButtonClass}
            >
              Done
            </button>
          </SelectFooter>
        </SelectPopoverPanel>
      )}
    </div>
  );
}
