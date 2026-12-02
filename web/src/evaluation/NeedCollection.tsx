import { EmptyState } from "../components/EmptyState";

/** What an evaluation page shows before a collection is chosen. */
export function NeedCollection({ title }: { title: string }) {
  return (
    <>
      <h1>{title}</h1>
      <EmptyState title="Choose a collection">
        Pick the collection whose evaluation sets you want from the selector at the top of the page.
      </EmptyState>
    </>
  );
}
