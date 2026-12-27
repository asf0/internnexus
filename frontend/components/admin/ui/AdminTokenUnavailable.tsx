export function AdminTokenUnavailable() {
  return (
    <div
      role="alert"
      className="border-border text-foreground-secondary rounded border p-4 text-sm"
    >
      Admin token unavailable. Please sign in again.
    </div>
  );
}
