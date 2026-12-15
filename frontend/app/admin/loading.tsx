/**
 * Shown inside the admin shell while a page's server data loads. Without it a
 * click on the sidebar waits for the whole server render with no feedback, and
 * Next skips prefetching these dynamic routes.
 */
export default function AdminLoading() {
  return (
    <>
      <div className="space-y-6" aria-busy="true">
        <div className="motion-safe:animate-pulse">
          <div className="bg-border h-7 w-48 rounded" />
          <div className="bg-surface-subtle mt-2 h-4 w-72 max-w-full rounded" />
        </div>
        <div className="grid grid-cols-4 gap-4 max-[1100px]:grid-cols-2 max-[600px]:grid-cols-1">
          {Array.from({ length: 4 }, (_, index) => (
            <div
              key={index}
              className="border-border bg-surface rounded-lg border p-5 motion-safe:animate-pulse"
            >
              <div className="bg-surface-subtle h-4 w-24 rounded" />
              <div className="bg-border mt-3 h-7 w-20 rounded" />
            </div>
          ))}
        </div>
        <div className="border-border bg-surface rounded-lg border motion-safe:animate-pulse">
          <div className="border-border border-b px-5 py-4">
            <div className="bg-border h-5 w-40 rounded" />
          </div>
          <div className="divide-border divide-y">
            {Array.from({ length: 8 }, (_, index) => (
              <div key={index} className="flex items-center gap-4 px-5 py-3.5">
                <div className="bg-surface-subtle h-4 flex-1 rounded" />
                <div className="bg-surface-subtle h-4 w-24 rounded" />
                <div className="bg-surface-subtle h-4 w-16 rounded" />
              </div>
            ))}
          </div>
        </div>
      </div>
      {/* Outside the busy region, which screen readers may keep quiet. */}
      <span className="sr-only" role="status">
        Loading…
      </span>
    </>
  );
}
