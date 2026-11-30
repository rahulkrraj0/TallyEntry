import { create } from "zustand";
import { persist } from "zustand/middleware";

interface FavoriteState {
  hrefs: string[];
  openSection: string | null;
  toggleFavorite: (href: string) => void;
  toggleSection: (section: string) => void;
}

export const useFavoriteStore = create<FavoriteState>()(
  persist(
    (set) => ({
      hrefs: [],
      openSection: "Workspace",
      toggleFavorite: (href) =>
        set((state) => ({
          hrefs: state.hrefs.includes(href)
            ? state.hrefs.filter((item) => item !== href)
            : [...state.hrefs, href],
        })),
      toggleSection: (section) =>
        set((state) => ({
          openSection: state.openSection === section ? null : section,
        })),
    }),
    {
      name: "tallyentry-favorites",
      skipHydration: true,
      partialize: (state) => ({ hrefs: state.hrefs, openSection: state.openSection }),
    },
  ),
);
