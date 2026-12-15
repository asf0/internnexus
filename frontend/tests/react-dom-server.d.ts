// react-dom 19 ships no type declarations and @types/react-dom is not a
// dependency; this declares the one server API the unit tests use.
declare module 'react-dom/server' {
  import type { ReactNode } from 'react';
  export function renderToString(element: ReactNode): string;
}
