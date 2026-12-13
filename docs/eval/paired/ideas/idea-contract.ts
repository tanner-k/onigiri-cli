// Stage next to garment-types.ts in BOTH disposable copies. No storage changes.
import type { GarmentRegion } from "./garment-types";

export interface MaterialObservation {
  sourceId: string;
  pieceId: string | null;
  material: "denim" | "woven-cotton" | "unknown";
  region: Pick<GarmentRegion, "id" | "kind" | "status">;
  avoid: boolean;
}

export interface ProjectIdea {
  project: "lined-tote" | "panel-hat";
  stage: "idea";
  assignments: {
    role: "body" | "lining" | "crown" | "brim";
    sourceId: string;
    pieceId: string;
    material: "denim" | "woven-cotton";
  }[];
  missing: ("lining" | "brim")[];
}
