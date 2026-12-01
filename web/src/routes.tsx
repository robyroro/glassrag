import { Navigate, type RouteObject } from "react-router";
import { AppShell } from "./components/AppShell";
import { CollectionsPage } from "./pages/CollectionsPage";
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
      { path: "playground", element: <PlaygroundPage /> },
      { path: "ingestion", element: <IngestionPage /> },
      { path: "system", element: <SystemPage /> },
      { path: "*", element: <NotFoundPage /> },
    ],
  },
];
