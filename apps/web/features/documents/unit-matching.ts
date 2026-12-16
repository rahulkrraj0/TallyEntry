export type TallyUnitOption = { name: string; original_name?: string };

export function findTallyUnit(units: TallyUnitOption[] | undefined, value: string): TallyUnitOption | undefined {
  const normalized = value.trim().toLocaleLowerCase();
  if (!normalized) return undefined;
  return units?.find((unit) => unit.name.trim().toLocaleLowerCase() === normalized);
}

function unitOriginalNameMatches(unit: TallyUnitOption, value: string) {
  const expected = value.trim().toLowerCase();
  if (!expected) return false;
  return [unit.name, unit.original_name ?? ""].some((entry) => entry.trim().toLowerCase() === expected);
}

export function validateSimpleUnitNames(options: {
  items: TallyUnitOption[];
  name: string;
  originalName: string;
  editingName?: string;
}): string | null {
  const trimmedName = options.name.trim();
  const trimmedOriginal = options.originalName.trim();
  const editingKey = (options.editingName ?? "").trim().toLowerCase();
  const others = editingKey
    ? options.items.filter((unit) => unit.name.trim().toLowerCase() !== editingKey)
    : options.items;

  if (!editingKey) {
    const existingByName = others.find((unit) => unit.name.trim().toLowerCase() === trimmedName.toLowerCase());
    if (existingByName) {
      return `Unit "${existingByName.name}" already exists in Tally. Select it instead of creating it again.`;
    }
    const usedAsOriginal = others.find((unit) => (unit.original_name ?? "").trim().toLowerCase() === trimmedName.toLowerCase());
    if (usedAsOriginal) {
      return `Unit name "${trimmedName}" is already used as Original name by unit "${usedAsOriginal.name}". Select "${usedAsOriginal.name}" or choose a different Name.`;
    }
  }
  if (!trimmedOriginal) return null;
  if (trimmedOriginal.toLowerCase() === trimmedName.toLowerCase()) {
    return "Original name cannot be the same as the unit Name in Tally. Leave Original name blank or enter a formal name (e.g. Pieces).";
  }
  const duplicate = others.find((unit) => unitOriginalNameMatches(unit, trimmedOriginal));
  if (duplicate) {
    return `Original name is already used by unit "${duplicate.name}". Enter a unique original name or leave it blank.`;
  }
  return null;
}
