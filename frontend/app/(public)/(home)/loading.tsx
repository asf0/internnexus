// Mirrors the home page (hero, toolbar, quick filters, job cards) so the
// layout does not jump when the streamed page replaces it. The site header
// comes from the layout and is already on screen.

function JobCardSkeleton() {
  return (
    <div className="border-border bg-surface flex animate-pulse gap-3 rounded-xl border p-4 sm:gap-4 sm:p-5">
      <div className="bg-surface-subtle h-10 w-10 shrink-0 rounded-lg" />
      <div className="flex-1">
        <div className="bg-border h-5 w-2/3 rounded" />
        <div className="bg-surface-subtle mt-2 h-4 w-1/3 rounded" />
        <div className="mt-3 flex gap-2">
          <div className="bg-surface-subtle h-6 w-24 rounded-full" />
          <div className="bg-surface-subtle h-6 w-20 rounded-full" />
        </div>
      </div>
    </div>
  );
}

export default function HomeLoading() {
  return (
    <div className="space-y-6" aria-busy="true" aria-label="Loading jobs">
      <div className="max-w-3xl animate-pulse space-y-3 pt-2">
        <div className="bg-border h-9 w-full max-w-xl rounded" />
        <div className="bg-border h-9 w-2/3 max-w-md rounded" />
        <div className="bg-surface-subtle h-4 w-full rounded" />
        <div className="bg-surface-subtle h-4 w-4/5 rounded" />
      </div>
      <div className="animate-pulse space-y-3 py-3">
        <div className="flex flex-col gap-3 sm:flex-row">
          <div className="bg-border h-11 flex-1 rounded-lg" />
          <div className="flex gap-3">
            <div className="bg-surface-subtle h-11 flex-1 rounded-lg sm:w-32 sm:flex-none" />
            <div className="bg-surface-subtle h-11 flex-1 rounded-lg sm:w-40 sm:flex-none" />
          </div>
        </div>
        <div className="flex gap-2">
          {[28, 24, 22, 26].map((width) => (
            <div
              key={width}
              className="bg-surface-subtle h-9 rounded-full"
              style={{ width: `${width * 0.25}rem` }}
            />
          ))}
        </div>
      </div>
      <div className="space-y-3">
        {Array.from({ length: 5 }, (_, index) => (
          <JobCardSkeleton key={index} />
        ))}
      </div>
      <span className="sr-only">Loading job opportunities…</span>
    </div>
  );
}
