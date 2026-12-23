"use client";

import { useEffect, useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { FormError } from "@/features/auth/form-error";
import { FormField } from "@/features/auth/form-field";
import { apiRequest } from "@/lib/api/client";
import type { MutationResult } from "@/lib/api/schemas";

import { findTallyUnit, validateSimpleUnitNames } from "@/features/documents/unit-matching";
import { useCreateCatalogMaster, useUpdateCatalogMaster } from "./catalog-api";

type CatalogRow = Record<string, unknown> & { name?: string };
type Values = Record<string, string | boolean>;

const EMPTY: Values = {
  name: "",
  parent: "",
  unit: "",
  category: "",
  product_code: "",
  hsn_code: "",
  opening_balance: "0",
  opening_rate: "0",
  is_simple: true,
  base_unit: "",
  additional_unit: "",
  original_name: "",
  conversion: "1",
  decimal_places: "0",
  allocate_revenue: true,
  allocate_non_revenue: false,
};

const DECIMAL = /^-?\d+(\.\d{1,4})?$/;
const CREATE_PARENT_OPTION = "__create_parent__";
const CREATE_CATEGORY_OPTION = "__create_category__";
const CREATE_UNIT_OPTION = "__create_unit__";

function CatalogFormError({ error }: { error: unknown }) {
  if (error instanceof Error && /DUPLICATE ORIGINAL NAME|TALLY_UNIT_ORIGINAL_NAME_DUPLICATE/i.test(error.message)) {
    return (
      <p role="alert" className="rounded-md border border-destructive/25 bg-destructive/5 px-3 py-2 text-sm text-destructive">
        Tally rejected the Original name as a duplicate (in Tally, Original name must be blank or different from the unit Name and all existing unit names). Enter a unique Original name (for example, Pieces) or update/restart the Bridge to leave it blank.
      </p>
    );
  }
  return <FormError error={error} />;
}

export function CatalogMasterDialog({
  companyId,
  endpoint,
  title,
  master,
  open,
  initialName,
  initialParent,
  initialUnit,
  initialProductCode,
  initialHsnCode,
  onClose,
  onResult,
  onCreated,
}: {
  companyId: string;
  endpoint: string;
  title: string;
  master: CatalogRow | null;
  open: boolean;
  initialName?: string;
  initialParent?: string;
  initialUnit?: string;
  initialProductCode?: string;
  initialHsnCode?: string;
  onClose: () => void;
  onResult: (result: MutationResult, what: string) => void;
  onCreated?: (name: string) => void;
}) {
  const create = useCreateCatalogMaster(companyId);
  const createDependency = useCreateCatalogMaster(companyId);
  const update = useUpdateCatalogMaster(companyId);
  const mutation = master ? update : create;
  const [values, setValues] = useState<Values>(EMPTY);
  const [problem, setProblem] = useState<string | null>(null);
  const [dependencyToCreate, setDependencyToCreate] = useState<
    "groups" | "stock-groups" | "units" | "godowns" | "cost-centres" | "cost-categories" | "stock-categories" | "voucher-types" | null
  >(null);
  const [dependencyName, setDependencyName] = useState("");
  const [dependencyOriginalName, setDependencyOriginalName] = useState("");
  const [dependencyParent, setDependencyParent] = useState("");
  const parentEndpoint = endpoint === "groups"
    ? "groups"
    : endpoint === "stock-groups" || endpoint === "stock-items"
      ? "stock-groups"
      : endpoint === "godowns"
        ? "godowns"
        : endpoint === "cost-centres"
          ? "cost-centres"
          : endpoint === "voucher-types"
            ? "voucher-types"
            : null;
  const parentLabel = parentEndpoint === "groups"
    ? "group"
    : parentEndpoint === "stock-groups"
      ? "stock group"
      : parentEndpoint === "godowns"
        ? "godown"
        : parentEndpoint === "voucher-types"
          ? "voucher type"
          : "cost centre";
  const needsExistingParent = endpoint === "godowns" || endpoint === "cost-centres";
  const parents = useQuery({
    queryKey: ["companies", companyId, parentEndpoint ?? "no-parent"],
    enabled: open && parentEndpoint !== null,
    staleTime: 5 * 60_000,
    refetchOnWindowFocus: false,
    queryFn: ({ signal }) => apiRequest(
      `/companies/${companyId}/${parentEndpoint}?limit=1000`,
      z.object({ items: z.array(z.object({ name: z.string() })) }),
      { signal },
    ),
  });
  const units = useQuery({
    queryKey: ["companies", companyId, "units"],
    enabled: open && (endpoint === "stock-items" || endpoint === "units"),
    staleTime: 5 * 60_000,
    refetchOnWindowFocus: false,
    queryFn: ({ signal }) => apiRequest(
      `/companies/${companyId}/units?limit=1000`,
      z.object({ items: z.array(z.object({ name: z.string(), original_name: z.string().optional() })) }),
      { signal },
    ),
  });
  const categories = useQuery({
    queryKey: ["companies", companyId, endpoint === "stock-items" ? "stock-categories" : "cost-categories"],
    enabled: open && (endpoint === "cost-centres" || endpoint === "stock-items"),
    staleTime: 5 * 60_000,
    refetchOnWindowFocus: false,
    queryFn: ({ signal }) => apiRequest(
      `/companies/${companyId}/${endpoint === "stock-items" ? "stock-categories" : "cost-categories"}?limit=1000`,
      z.object({ items: z.array(z.object({ name: z.string() })) }),
      { signal },
    ),
  });
  const selectedBaseUnit = endpoint === "stock-items"
    ? findTallyUnit(units.data?.items, String(values.unit))
    : undefined;

  useEffect(() => {
    if (!open) return;
    setProblem(null);
    setDependencyToCreate(null);
    setDependencyName("");
    setDependencyOriginalName("");
    setDependencyParent("");
    setValues(master ? {
      ...EMPTY,
      name: String(master.name ?? ""),
      parent: String(master.parent ?? ""),
      unit: String(master.unit ?? ""),
      category: String(master.category ?? ""),
      product_code: String(master.product_code ?? ""),
      hsn_code: String(master.hsn_code ?? ""),
      is_simple: master.is_simple !== false,
      base_unit: String(master.base_unit ?? ""),
      additional_unit: String(master.additional_unit ?? ""),
      original_name: String(master.original_name ?? ""),
      conversion: String(master.conversion ?? "1"),
      decimal_places: String(master.decimal_places ?? "0"),
      allocate_revenue: master.allocate_revenue !== false,
      allocate_non_revenue: master.allocate_non_revenue === true,
    } : {
      ...EMPTY,
      name: initialName ?? "",
      parent: !needsExistingParent || initialParent?.trim().toLowerCase() !== "primary" ? initialParent ?? "" : "",
      unit: initialUnit ?? "",
      product_code: initialProductCode ?? "",
      hsn_code: initialHsnCode ?? "",
    });
    create.reset();
    createDependency.reset();
    update.reset();
  }, [open, master, initialName, initialParent, initialUnit, initialProductCode, initialHsnCode, endpoint]); // reset when opening for a different master or import item

  const set = (key: string, value: string | boolean) => setValues((current) => ({ ...current, [key]: value }));

  function createRequiredMaster(dependency: NonNullable<typeof dependencyToCreate>) {
    const name = dependencyName.trim();
    if (!name) {
      setProblem("Enter a name for the new dependency");
      return;
    }
    if ((dependency === "godowns" || dependency === "cost-centres") && !dependencyParent.trim()) {
      setProblem(`Select an existing parent ${dependency === "godowns" ? "godown" : "cost centre"} first.`);
      return;
    }
    const originalName = dependencyOriginalName.trim();
    if (dependency === "units") {
      if (units.isPending || units.isError) {
        setProblem("Could not verify unit names from Tally. Refresh the unit list and try again.");
        return;
      }
      const unitError = validateSimpleUnitNames({
        items: units.data?.items ?? [],
        name,
        originalName,
      });
      if (unitError) {
        setProblem(unitError);
        return;
      }
    }
    const body: Record<string, string | boolean> = dependency === "units"
      ? { name, is_simple: true, original_name: originalName, decimal_places: "0" }
      : dependency === "cost-categories"
        ? { name, allocate_revenue: true, allocate_non_revenue: false }
        : dependency === "stock-categories"
          ? { name }
          : dependency === "stock-groups"
            ? { name }
            : dependency === "godowns" || dependency === "cost-centres"
              ? { name, parent: dependencyParent.trim() }
              : { name, parent: "" };
    createDependency.mutate({ endpoint: dependency, body }, {
      onSuccess: (result) => {
        const label = dependency === "units" ? "unit"
          : dependency === "stock-groups" ? "stock group"
            : dependency === "cost-categories" ? "cost category"
              : dependency === "stock-categories" ? "stock category"
              : dependency === "cost-centres" ? "cost centre"
                : dependency === "godowns" ? "godown" : "group";
        onResult(result, `Create ${label} "${name}"`);
        if (result.status !== "SUCCEEDED") {
          setProblem(result.error ?? `The ${label} was not confirmed as created. Resolve its status before continuing.`);
          return;
        }
        set(dependency === "units" ? "unit" : dependency === "cost-categories" || dependency === "stock-categories" ? "category" : "parent", name);
        setDependencyToCreate(null);
        setDependencyName("");
        setDependencyOriginalName("");
        setDependencyParent("");
        setProblem(null);
      },
    });
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = String(values.name).trim();
    const parent = String(values.parent).trim();
    if (!name) return setProblem("Name is required");
    if (endpoint !== "groups" && endpoint !== "units" && endpoint !== "cost-categories" && endpoint !== "stock-groups" && endpoint !== "stock-items" && !parent) {
      return setProblem("Parent is required");
    }
    if (endpoint === "stock-items") {
      if (units.isPending || units.isError) {
        return setProblem("Could not verify unit names from Tally. Refresh the unit list and try again.");
      }
      if (!selectedBaseUnit) {
        return setProblem("Select an existing Tally unit or create the unit before creating this stock item.");
      }
    }
    if (endpoint === "stock-items" && (!DECIMAL.test(String(values.opening_balance)) || !DECIMAL.test(String(values.opening_rate)))) {
      return setProblem("Opening quantity and rate must be valid decimals");
    }
    if (endpoint === "units" && Boolean(values.is_simple) && !/^\d+$/.test(String(values.decimal_places))) {
      return setProblem("Decimal places must be a non-negative whole number");
    }
    if (endpoint === "units" && Boolean(values.is_simple)) {
      if (units.isPending || units.isError) {
        return setProblem("Could not verify unit names from Tally. Refresh the unit list and try again.");
      }
      const originalName = String(values.original_name).trim();
      const unitError = validateSimpleUnitNames({
        items: units.data?.items ?? [],
        name,
        originalName,
        editingName: master?.name ? String(master.name) : undefined,
      });
      if (unitError) {
        return setProblem(unitError);
      }
    }
    if (endpoint === "units" && !Boolean(values.is_simple)) {
      if (!String(values.base_unit).trim() || !String(values.additional_unit).trim()) {
        return setProblem("Base unit and additional unit are required for a compound unit");
      }
      if (!DECIMAL.test(String(values.conversion)) || Number(values.conversion) <= 0) {
        return setProblem("Conversion must be a positive number");
      }
    }

    const body: Record<string, string | boolean> = { name };
    if (endpoint !== "units" && endpoint !== "cost-categories" && parent) body.parent = parent;
    if (endpoint === "stock-items") {
      if (!selectedBaseUnit) {
        return setProblem("Select an existing Tally unit or create the unit before creating this stock item.");
      }
      body.unit = selectedBaseUnit.name;
      const productCode = String(values.product_code).trim();
      if (productCode) body.product_code = productCode;
      const hsnCode = String(values.hsn_code).trim();
      if (hsnCode) body.hsn_code = hsnCode;
      const category = String(values.category).trim();
      if (category) body.category = category;
      if (!master) {
        body.opening_balance = String(values.opening_balance || "0");
        body.opening_rate = String(values.opening_rate || "0");
      }
    } else if (endpoint === "cost-centres") {
      body.category = String(values.category).trim();
    } else if (endpoint === "units") {
      body.is_simple = Boolean(values.is_simple);
      if (Boolean(values.is_simple)) {
        body.original_name = String(values.original_name).trim();
        body.decimal_places = String(values.decimal_places);
      } else {
        body.base_unit = String(values.base_unit).trim();
        body.additional_unit = String(values.additional_unit).trim();
        body.conversion = String(values.conversion);
      }
    } else if (endpoint === "cost-categories") {
      body.allocate_revenue = Boolean(values.allocate_revenue);
      body.allocate_non_revenue = Boolean(values.allocate_non_revenue);
    }

    const oldName = master?.name;
    const run = master
      ? update.mutate({ endpoint, name: String(oldName), body }, { onSuccess: (r) => { onResult(r, `Update ${title.toLowerCase()} "${oldName}"`); onClose(); } })
      : create.mutate({ endpoint, body }, { onSuccess: (r) => {
        onResult(r, `Create ${title.toLowerCase()} "${name}"`);
        if (r.status === "SUCCEEDED") onCreated?.(name);
        onClose();
      } });
    return run;
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={master ? `Edit ${title.toLowerCase()}` : `New ${title.toLowerCase()}`}
      description="Changes are sent to Tally through the connected Bridge."
    >
      <form className="space-y-3" onSubmit={submit}>
        <FormField id="master-name" label="Name">
          <Input id="master-name" autoFocus value={String(values.name)} onChange={(e) => set("name", e.target.value)} maxLength={255} />
        </FormField>
        {parentEndpoint && !master && endpoint !== "stock-items" ? (
          <>
            <FormField id="master-parent" label={endpoint === "stock-groups" ? "Under stock group" : "Parent"}>
              <select
                id="master-parent"
                className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                value={dependencyToCreate === parentEndpoint ? CREATE_PARENT_OPTION : String(values.parent)}
                onChange={(event) => {
                  if (event.target.value === CREATE_PARENT_OPTION) {
                    setDependencyToCreate(parentEndpoint);
                    setDependencyName("");
                    setDependencyParent("");
                    setProblem(null);
                  } else {
                    if (dependencyToCreate === parentEndpoint) {
                      setDependencyToCreate(null);
                      setDependencyParent("");
                    }
                    set("parent", event.target.value);
                  }
                }}
                disabled={parents.isPending}
              >
                <option value="">
                  {endpoint === "stock-groups" || endpoint === "groups"
                    ? "Primary (top-level)"
                    : needsExistingParent
                      ? `Select an existing ${parentLabel}`
                      : `Select an existing ${parentLabel} or choose Primary`}
                </option>
                {!["stock-groups", "groups", "godowns", "cost-centres"].includes(endpoint)
                  ? <option value="Primary">Primary (top-level)</option>
                  : null}
                {(parents.data?.items ?? []).filter((item) => item.name.toLowerCase() !== "primary").map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}
                <option value={CREATE_PARENT_OPTION}>Create new {parentLabel}…</option>
              </select>
            </FormField>
            {needsExistingParent && !parents.isPending && !parents.isError && !parents.data?.items.length ? (
              <p className="text-xs text-warning">
                No existing {parentLabel} is available. Create the first top-level {parentLabel} in Tally, then refresh; this Bridge requires an existing parent for new {endpoint === "godowns" ? "godowns" : "cost centres"}.
              </p>
            ) : null}
            {parents.isError ? <p role="alert" className="text-sm text-destructive">Could not load {parentLabel} options from Tally.</p> : null}
            {dependencyToCreate === parentEndpoint ? (
              <div className="space-y-2 rounded-md border p-3">
                <p className="text-sm font-medium">Create {parentLabel} first</p>
                <Input
                  aria-label={`New ${parentLabel} name`}
                  autoFocus
                  value={dependencyName}
                  onChange={(event) => setDependencyName(event.target.value)}
                  maxLength={255}
                  placeholder={`${parentLabel.charAt(0).toUpperCase()}${parentLabel.slice(1)} name`}
                />
                {dependencyToCreate === "godowns" || dependencyToCreate === "cost-centres" ? (
                  <>
                    <FormField id="dependency-parent" label={`Parent ${parentLabel}`}>
                      <select
                        id="dependency-parent"
                        className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                        value={dependencyParent}
                        onChange={(event) => setDependencyParent(event.target.value)}
                        disabled={parents.isPending || parents.isError}
                      >
                        <option value="">Select an existing {parentLabel}</option>
                        {(parents.data?.items ?? []).filter((item) => item.name.toLowerCase() !== "primary")
                          .map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}
                      </select>
                    </FormField>
                    {!parents.isPending && !parents.isError && !parents.data?.items.length ? (
                      <p className="text-xs text-warning">
                        No existing parent is available. Create a top-level {parentLabel} in Tally first, then refresh.
                      </p>
                    ) : null}
                  </>
                ) : (
                  <p className="text-xs text-muted-foreground">This will be created under Primary so it can be selected here.</p>
                )}
                <div className="flex justify-end gap-2">
                  <Button type="button" size="sm" variant="outline" onClick={() => { setDependencyToCreate(null); setDependencyParent(""); }} disabled={createDependency.isPending}>Cancel</Button>
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => createRequiredMaster(parentEndpoint)}
                    disabled={createDependency.isPending || !dependencyName.trim() ||
                      ((dependencyToCreate === "godowns" || dependencyToCreate === "cost-centres") &&
                        (parents.isPending || parents.isError || !dependencyParent.trim()))}
                  >
                    {createDependency.isPending ? "Creating…" : "Create and select"}
                  </Button>
                </div>
                <CatalogFormError error={createDependency.error} />
              </div>
            ) : null}
            </>
        ) : null}
        {endpoint === "stock-items" ? (
          <>
            <FormField id="master-parent" label="Stock group (optional)">
              <select
                id="master-parent"
                className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                value={dependencyToCreate === "stock-groups" ? CREATE_PARENT_OPTION : String(values.parent)}
                onChange={(event) => {
                  if (event.target.value === CREATE_PARENT_OPTION) {
                    setDependencyToCreate("stock-groups");
                    setDependencyName("");
                    setProblem(null);
                  } else {
                    if (dependencyToCreate === "stock-groups") setDependencyToCreate(null);
                    set("parent", event.target.value);
                  }
                }}
                disabled={parents.isPending}
              >
                <option value="">No stock group (Primary, optional)</option>
                {(parents.data?.items ?? []).map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}
                <option value={CREATE_PARENT_OPTION}>Create new stock group…</option>
              </select>
            </FormField>
            {dependencyToCreate === "stock-groups" ? (
              <div className="space-y-2 rounded-md border p-3">
                <p className="text-sm font-medium">Create stock group first</p>
                <Input aria-label="New stock group name" autoFocus value={dependencyName} onChange={(event) => setDependencyName(event.target.value)} maxLength={255} placeholder="Stock group name" />
                <p className="text-xs text-muted-foreground">This will be created as a top-level stock group.</p>
                <div className="flex justify-end gap-2">
                  <Button type="button" size="sm" variant="outline" onClick={() => setDependencyToCreate(null)} disabled={createDependency.isPending}>Cancel</Button>
                  <Button type="button" size="sm" onClick={() => createRequiredMaster("stock-groups")} disabled={createDependency.isPending || !dependencyName.trim()}>
                    {createDependency.isPending ? "Creating…" : "Create and select"}
                  </Button>
                </div>
                <CatalogFormError error={createDependency.error} />
              </div>
            ) : null}
            <FormField id="master-unit" label="Base unit">
              <select
                id="master-unit"
                className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                value={dependencyToCreate === "units" ? CREATE_UNIT_OPTION : selectedBaseUnit?.name ?? ""}
                onChange={(event) => {
                  if (event.target.value === CREATE_UNIT_OPTION) {
                    setDependencyToCreate("units");
                    setDependencyName("");
                    setDependencyOriginalName("");
                    setProblem(null);
                  } else {
                    if (dependencyToCreate === "units") setDependencyToCreate(null);
                    set("unit", event.target.value);
                  }
                }}
                disabled={units.isPending}
              >
                <option value="">Select an existing unit</option>
                {(units.data?.items ?? []).map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}
                <option value={CREATE_UNIT_OPTION}>Create new unit…</option>
              </select>
            </FormField>
            {!units.isPending && !units.isError && !selectedBaseUnit ? (
              <p role="alert" className="text-sm text-warning">
                {values.unit
                  ? `The imported unit '${String(values.unit)}' is not in this Tally company. Create that unit here or select an existing one before creating the stock item.`
                  : "Select an existing Tally unit or create one before creating the stock item."}
              </p>
            ) : null}
            {dependencyToCreate === "units" ? (
              <div className="space-y-2 rounded-md border p-3">
                <p className="text-sm font-medium">Create simple unit first</p>
                <Input aria-label="New units name" autoFocus value={dependencyName} onChange={(event) => setDependencyName(event.target.value)} maxLength={255} placeholder="Unit name" />
                <Input aria-label="New unit original name" value={dependencyOriginalName} onChange={(event) => { setDependencyOriginalName(event.target.value); setProblem(null); }} maxLength={255} placeholder="Optional formal name (e.g. Pieces)" />
                <div className="flex justify-end gap-2">
                  <Button type="button" size="sm" variant="outline" onClick={() => setDependencyToCreate(null)} disabled={createDependency.isPending}>Cancel</Button>
                  <Button type="button" size="sm" onClick={() => createRequiredMaster("units")} disabled={createDependency.isPending || units.isPending || units.isError || !dependencyName.trim()}>
                    {createDependency.isPending ? "Creating…" : "Create and select"}
                  </Button>
                </div>
                <CatalogFormError error={createDependency.error} />
              </div>
            ) : null}
            {(parents.isError || units.isError) ? (
              <p role="alert" className="text-sm text-destructive">Could not load stock groups or units from Tally. Refresh and try again.</p>
            ) : null}
          </>
        ) : endpoint !== "units" && endpoint !== "cost-categories" && endpoint !== "stock-items" && (!parentEndpoint || master) ? (
          <FormField id="master-parent" label={endpoint === "stock-items" ? "Stock group" : "Parent"}>
            <Input id="master-parent" value={String(values.parent)} onChange={(e) => set("parent", e.target.value)} maxLength={255} />
          </FormField>
        ) : null}
        {endpoint === "stock-items" ? (
          <>
            <FormField id="master-product-code" label="Product code / Part No. (optional)">
              <Input
                id="master-product-code"
                value={String(values.product_code)}
                onChange={(event) => set("product_code", event.target.value)}
                maxLength={100}
              />
              <p className="text-xs text-muted-foreground">
                Saved as Tally PARTNO (must be unique across stock items). Leave blank if you only want to save an HSN code.
              </p>
            </FormField>
            <FormField id="master-hsn-code" label="HSN code (optional)">
              <Input
                id="master-hsn-code"
                value={String(values.hsn_code)}
                onChange={(event) => set("hsn_code", event.target.value)}
                maxLength={50}
              />
              <p className="text-xs text-muted-foreground">
                Saved in Tally HSN details (HSNDETAILS.LIST). Multiple stock items can share the same HSN code.
              </p>
            </FormField>
            <FormField id="master-category" label="Stock category (optional)">
              <select
                id="master-category"
                className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                value={dependencyToCreate === "stock-categories" ? CREATE_CATEGORY_OPTION : String(values.category)}
                onChange={(event) => {
                  if (event.target.value === CREATE_CATEGORY_OPTION) {
                    setDependencyToCreate("stock-categories");
                    setDependencyName("");
                    setProblem(null);
                  } else {
                    if (dependencyToCreate === "stock-categories") setDependencyToCreate(null);
                    set("category", event.target.value);
                  }
                }}
                disabled={categories.isPending}
              >
                <option value="">No stock category (optional)</option>
                {(categories.data?.items ?? []).map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}
                <option value={CREATE_CATEGORY_OPTION}>Create new stock category…</option>
              </select>
              {categories.isError ? <p role="alert" className="text-sm text-destructive">Could not load stock categories from Tally.</p> : null}
            </FormField>
            {dependencyToCreate === "stock-categories" ? (
              <div className="space-y-2 rounded-md border p-3">
                <p className="text-sm font-medium">Create stock category first</p>
                <Input aria-label="New stock category name" autoFocus value={dependencyName} onChange={(event) => setDependencyName(event.target.value)} maxLength={255} placeholder="Stock category name" />
                <p className="text-xs text-muted-foreground">This will be created as a top-level stock category.</p>
                <div className="flex justify-end gap-2">
                  <Button type="button" size="sm" variant="outline" onClick={() => setDependencyToCreate(null)} disabled={createDependency.isPending}>Cancel</Button>
                  <Button type="button" size="sm" onClick={() => createRequiredMaster("stock-categories")} disabled={createDependency.isPending || !dependencyName.trim()}>
                    {createDependency.isPending ? "Creating…" : "Create and select"}
                  </Button>
                </div>
                <CatalogFormError error={createDependency.error} />
              </div>
            ) : null}
          </>
        ) : null}
        {endpoint === "stock-items" && !master ? (
          <div className="grid gap-3 sm:grid-cols-2">
            <FormField id="opening-balance" label="Opening quantity">
              <Input id="opening-balance" inputMode="decimal" value={String(values.opening_balance)} onChange={(e) => set("opening_balance", e.target.value)} />
            </FormField>
            <FormField id="opening-rate" label="Opening rate">
              <Input id="opening-rate" inputMode="decimal" value={String(values.opening_rate)} onChange={(e) => set("opening_rate", e.target.value)} />
            </FormField>
          </div>
        ) : null}
        {endpoint === "cost-centres" ? (
          <>
            <FormField id="master-category" label="Cost category">
              <select
                id="master-category"
                className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                value={dependencyToCreate === "cost-categories" ? CREATE_CATEGORY_OPTION : String(values.category)}
                onChange={(event) => {
                  if (event.target.value === CREATE_CATEGORY_OPTION) {
                    setDependencyToCreate("cost-categories");
                    setDependencyName("");
                    setProblem(null);
                  } else {
                    if (dependencyToCreate === "cost-categories") setDependencyToCreate(null);
                    set("category", event.target.value);
                  }
                }}
                disabled={categories.isPending}
              >
                <option value="">Select a cost category (if enabled)</option>
                {(categories.data?.items ?? []).map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}
                <option value={CREATE_CATEGORY_OPTION}>Create new cost category…</option>
              </select>
            </FormField>
            {categories.isError ? <p role="alert" className="text-sm text-destructive">Could not load cost categories from Tally.</p> : null}
            {dependencyToCreate === "cost-categories" ? (
              <div className="space-y-2 rounded-md border p-3">
                <p className="text-sm font-medium">Create cost category first</p>
                <Input aria-label="New cost category name" autoFocus value={dependencyName} onChange={(event) => setDependencyName(event.target.value)} maxLength={255} placeholder="Cost category name" />
                <div className="flex justify-end gap-2">
                  <Button type="button" size="sm" variant="outline" onClick={() => setDependencyToCreate(null)} disabled={createDependency.isPending}>Cancel</Button>
                  <Button type="button" size="sm" onClick={() => createRequiredMaster("cost-categories")} disabled={createDependency.isPending || !dependencyName.trim()}>
                    {createDependency.isPending ? "Creating…" : "Create and select"}
                  </Button>
                </div>
                <CatalogFormError error={createDependency.error} />
              </div>
            ) : null}
          </>
        ) : null}
        {dependencyToCreate === "units" && endpoint !== "stock-items" ? (
          <div className="space-y-2 rounded-md border p-3">
            <p className="text-sm font-medium">Create simple unit first</p>
            <Input
              aria-label="New units name"
              autoFocus
              value={dependencyName}
              onChange={(event) => setDependencyName(event.target.value)}
              maxLength={255}
              placeholder="Unit name"
            />
            <Input
              aria-label="New unit original name"
              value={dependencyOriginalName}
              onChange={(event) => { setDependencyOriginalName(event.target.value); setProblem(null); }}
              maxLength={255}
              placeholder="Optional formal name (e.g. Pieces)"
            />
            <div className="flex justify-end gap-2">
              <Button type="button" size="sm" variant="outline" onClick={() => setDependencyToCreate(null)} disabled={createDependency.isPending}>Cancel</Button>
              <Button type="button" size="sm" onClick={() => createRequiredMaster("units")} disabled={createDependency.isPending || units.isPending || units.isError || !dependencyName.trim()}>
                {createDependency.isPending ? "Creating…" : "Create and select"}
              </Button>
            </div>
            <CatalogFormError error={createDependency.error} />
          </div>
        ) : null}
        {endpoint === "units" ? (
          <>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={Boolean(values.is_simple)} onChange={(e) => set("is_simple", e.target.checked)} />
              Simple unit
            </label>
            {Boolean(values.is_simple) ? (
              <>
                <FormField id="master-original-unit-name" label="Original name">
                  <Input id="master-original-unit-name" value={String(values.original_name)} onChange={(e) => set("original_name", e.target.value)} maxLength={255} placeholder="Optional formal name (e.g. Pieces)" />
                </FormField>
                <FormField id="master-decimal-places" label="Decimal places">
                  <Input id="master-decimal-places" type="number" min="0" step="1" value={String(values.decimal_places)} onChange={(e) => set("decimal_places", e.target.value)} />
                </FormField>
              </>
            ) : (
              <>
                <FormField id="master-base-unit" label="Base unit">
                  <Input id="master-base-unit" value={String(values.base_unit)} onChange={(e) => set("base_unit", e.target.value)} maxLength={255} />
                </FormField>
                <FormField id="master-additional-unit" label="Additional unit">
                  <Input id="master-additional-unit" value={String(values.additional_unit)} onChange={(e) => set("additional_unit", e.target.value)} maxLength={255} />
                </FormField>
                <FormField id="master-unit-conversion" label="Conversion">
                  <Input id="master-unit-conversion" type="number" min="0.0001" step="any" value={String(values.conversion)} onChange={(e) => set("conversion", e.target.value)} />
                </FormField>
              </>
            )}
          </>
        ) : null}
        {endpoint === "cost-categories" ? (
          <>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={Boolean(values.allocate_revenue)} onChange={(e) => set("allocate_revenue", e.target.checked)} />
              Allocate revenue
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={Boolean(values.allocate_non_revenue)} onChange={(e) => set("allocate_non_revenue", e.target.checked)} />
              Allocate non-revenue
            </label>
          </>
        ) : null}
        {problem ? <p role="alert" className="text-sm text-destructive">{problem}</p> : null}
        <CatalogFormError error={mutation.error} />
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={onClose} disabled={mutation.isPending}>Cancel</Button>
          <Button
            type="submit"
            disabled={mutation.isPending || createDependency.isPending ||
              (endpoint === "stock-items" && (units.isPending || units.isError || !selectedBaseUnit))}
          >
            {mutation.isPending ? "Saving…" : master ? "Save changes" : "Create"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
