import { create } from "zustand";
import { persist } from "zustand/middleware";

interface FavoriteState {
  hrefs: string[];
  collapsedSections: string[];
  toggleFavorite: (href: string) => void;
  toggleSection: (section: string) => void;
}

export const useFavoriteStore = create<FavoriteState>()(
  persist(
    (set) => ({
      hrefs: [],
      collapsedSections: [],
      toggleFavorite: (href) =>
        set((state) => ({
          hrefs: state.hrefs.includes(href)
            ? state.hrefs.filter((item) => item !== href)
            : [...state.hrefs, href],
        })),
      toggleSection: (section) =>
        set((state) => ({
          collapsedSections: state.collapsedSections.includes(section)
            ? state.collapsedSections.filter((item) => item !== section)
            : [...state.collapsedSections, section],
        })),
    }),
    {
      name: "tallyentry-favorites",
      skipHydration: true,
      partialize: (state) => ({ hrefs: state.hrefs, collapsedSections: state.collapsedSections }),
    },
  ),
);
