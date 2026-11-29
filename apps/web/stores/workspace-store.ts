import { create } from "zustand";
import { persist } from "zustand/middleware";

interface WorkspaceState {
  /** The company the user is working in. Client-side only: the API has no "active company" endpoint. */
  activeCompanyId: string | null;
  setActiveCompanyId: (id: string | null) => void;
}

/**
 * Persists only a company id (not a secret). Every API call still carries the company id
 * explicitly and the backend re-checks that it belongs to the user's organization.
 */
export const useWorkspaceStore = create<WorkspaceState>()(
  persist(
    (set) => ({
      activeCompanyId: null,
      setActiveCompanyId: (id) => set({ activeCompanyId: id }),
    }),
    { name: "tallyentry-workspace", partialize: (state) => ({ activeCompanyId: state.activeCompanyId }) },
  ),
);
