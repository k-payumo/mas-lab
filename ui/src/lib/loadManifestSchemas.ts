import Ajv from "ajv";
import addFormats from "ajv-formats";
import { parse as parseYaml } from "yaml";
import type { ValidateFunction } from "ajv";

import { API_BASE_URL } from "@/api/apiCalls";
import agentSchemaFallback from "@/schemas/agent.schema.yaml?raw";
import masSchemaFallback from "@/schemas/mas.schema.yaml?raw";

export type ManifestValidators = {
  validateMas: ValidateFunction;
  validateAgent: ValidateFunction;
};

let _validators: ManifestValidators | null = null;
let _loadPromise: Promise<ManifestValidators> | null = null;

function compileValidators(agentYaml: string, masYaml: string): ManifestValidators {
  const masSchema = parseYaml(masYaml) as Record<string, unknown>;
  const agentSchema = parseYaml(agentYaml) as Record<string, unknown>;

  masSchema.$id = "mas-manifest";
  agentSchema.$id = "agent-manifest";

  const ajv = new Ajv({ allErrors: true, strict: false, validateSchema: false });
  addFormats(ajv);

  return {
    validateMas: ajv.compile(masSchema),
    validateAgent: ajv.compile(agentSchema),
  };
}

async function fetchSchemaText(id: string): Promise<string | null> {
  try {
    const response = await fetch(`${API_BASE_URL}/api/schemas/${id}`);
    if (!response.ok) {
      return null;
    }
    return response.text();
  } catch {
    return null;
  }
}

/** Load agent + MAS JSON Schemas from the controller, with bundled YAML fallback. */
export async function loadManifestSchemas(): Promise<ManifestValidators> {
  if (_validators) {
    return _validators;
  }
  if (_loadPromise) {
    return _loadPromise;
  }

  _loadPromise = (async () => {
    const [agentYaml, masYaml] = await Promise.all([
      fetchSchemaText("agent"),
      fetchSchemaText("mas"),
    ]);

    const validators = compileValidators(
      agentYaml ?? agentSchemaFallback,
      masYaml ?? masSchemaFallback,
    );
    _validators = validators;
    return validators;
  })();

  return _loadPromise;
}

export function getManifestValidators(): ManifestValidators {
  if (!_validators) {
    throw new Error("Manifest schemas not loaded — call loadManifestSchemas() first");
  }
  return _validators;
}

export function areManifestSchemasReady(): boolean {
  return _validators !== null;
}
