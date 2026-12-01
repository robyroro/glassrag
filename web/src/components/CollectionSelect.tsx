import { useCollections } from "../api/queries";
import { useCollectionParam } from "../hooks/useCollectionParam";

export function CollectionSelect() {
  const [collection, setCollection] = useCollectionParam();
  const { data, isPending } = useCollections();
  const names = data?.items.map((c) => c.name) ?? [];
  return (
    <label className="shell-field">
      <span>Collection</span>
      <select
        value={collection ?? ""}
        onChange={(event) => setCollection(event.target.value || null)}
        aria-busy={isPending}
      >
        <option value="">{isPending ? "Loading…" : "Choose a collection"}</option>
        {names.map((name) => (
          <option key={name} value={name}>
            {name}
          </option>
        ))}
      </select>
    </label>
  );
}
