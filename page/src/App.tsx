import { BrowserRouter, Route, Routes } from "react-router";
import { Layout } from "./components/Layout";
import { AdminPage } from "./pages/AdminPage";
import { ClaimPage } from "./pages/ClaimPage";
import { HomePage } from "./pages/HomePage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { StorePage } from "./pages/StorePage";

export function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<HomePage />} />
          <Route path="c/:token" element={<ClaimPage />} />
          <Route path="store" element={<StorePage />} />
          <Route path="admin" element={<AdminPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
