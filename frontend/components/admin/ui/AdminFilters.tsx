import type { ReactNode } from 'react';
import Link from 'next/link';
import { Search } from 'lucide-react';

const controlClass =
  'border-border bg-surface text-foreground placeholder:text-foreground-muted focus:ring-focus-ring h-9 w-full rounded-lg border px-3 text-sm focus:ring-2 focus:outline-none';

interface FilterFormProps {
  readonly action: string;
  readonly children: ReactNode;
  /** Shown as a Reset link when any filter is applied. */
  readonly active?: boolean;
  /** Query values to carry through a filter change (e.g. the current sort). */
  readonly preserve?: Readonly<Record<string, string | undefined>>;
}

/**
 * A plain GET form: filters live in the URL, so a filtered view can be shared
 * or bookmarked and works before JavaScript loads. Applying a filter always
 * returns to page 1 because the form does not carry `page`.
 */
export function FilterForm({ action, children, active = false, preserve = {} }: FilterFormProps) {
  return (
    <form method="get" action={action} role="search" className="flex flex-wrap items-end gap-3">
      {Object.entries(preserve).map(([name, value]) =>
        value ? <input key={name} type="hidden" name={name} value={value} /> : null
      )}
      {children}
      <div className="flex items-center gap-2">
        <button
          type="submit"
          className="bg-accent text-on-accent hover:bg-accent-hover focus-visible:ring-focus-ring h-9 rounded-lg px-4 text-sm font-medium focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:outline-none"
        >
          Apply
        </button>
        {active && (
          <Link
            href={action}
            className="text-foreground-secondary hover:bg-surface-subtle h-9 rounded-lg px-3 text-sm leading-9"
          >
            Reset
          </Link>
        )}
      </div>
    </form>
  );
}

interface FieldProps {
  readonly name: string;
  readonly label: string;
  readonly defaultValue?: string;
  readonly className?: string;
}

export function FilterText({
  name,
  label,
  defaultValue = '',
  placeholder,
  className = 'w-64',
  search = false,
}: FieldProps & { readonly placeholder?: string; readonly search?: boolean }) {
  return (
    <label className={`block max-w-full text-sm ${className}`}>
      <span className="text-foreground-secondary mb-1 block text-xs font-medium">{label}</span>
      <span className="relative block">
        {search && (
          <Search
            className="text-foreground-muted pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2"
            aria-hidden
          />
        )}
        <input
          key={defaultValue}
          type={search ? 'search' : 'text'}
          name={name}
          defaultValue={defaultValue}
          placeholder={placeholder}
          className={`${controlClass} ${search ? 'pl-9' : ''}`}
        />
      </span>
    </label>
  );
}

export function FilterSelect({
  name,
  label,
  defaultValue = '',
  options,
  className = 'w-44',
}: FieldProps & { readonly options: ReadonlyArray<{ value: string; label: string }> }) {
  return (
    <label className={`block max-w-full text-sm ${className}`}>
      <span className="text-foreground-secondary mb-1 block text-xs font-medium">{label}</span>
      <select key={defaultValue} name={name} defaultValue={defaultValue} className={controlClass}>
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </label>
  );
}

export function FilterDate({ name, label, defaultValue = '', className = 'w-40' }: FieldProps) {
  return (
    <label className={`block max-w-full text-sm ${className}`}>
      <span className="text-foreground-secondary mb-1 block text-xs font-medium">{label}</span>
      <input
        key={defaultValue}
        type="date"
        name={name}
        defaultValue={defaultValue}
        className={controlClass}
      />
    </label>
  );
}
