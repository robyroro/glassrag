import { Navigate, type RouteObject } from "react-router";
import { AppShell } from "./components/AppShell";
import { CollectionPage } from "./pages/CollectionPage";
import { CollectionsPage } from "./pages/CollectionsPage";
import { DocumentPage } from "./pages/DocumentPage";
import { EvalComparePage } from "./pages/EvalComparePage";
import { EvalRunPage } from "./pages/EvalRunPage";
import { EvalSetPage } from "./pages/EvalSetPage";
import { EvaluationSetsPage } from "./pages/EvaluationSetsPage";
import { IngestionPage } from "./pages/IngestionPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { PlaygroundPage } from "./pages/PlaygroundPage";
import { SystemPage } from "./pages/SystemPage";

export const routes: RouteObject[] = [
  {
    path: "/",
    element: <AppShell />,
    children: [
      { index: true, element: <Navigate to="/collections" replace /> },
      { path: "collections", element: <CollectionsPage /> },
      { path: "collections/:name", element: <CollectionPage /> },
      { path: "collections/:name/documents/:id", element: <DocumentPage /> },
      { path: "playground", element: <PlaygroundPage /> },
      { path: "evaluation", element: <EvaluationSetsPage /> },
      { path: "evaluation/sets/:setId", element: <EvalSetPage /> },
      { path: "evaluation/runs/:runId", element: <EvalRunPage /> },
      { path: "evaluation/compare", element: <EvalComparePage /> },
      { path: "ingestion", element: <IngestionPage /> },
      { path: "system", element: <SystemPage /> },
      { path: "*", element: <NotFoundPage /> },
    ],
  },
];
