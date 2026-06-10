import { useCallback, useMemo } from "react";
import type { MASManifest } from "@/types/mas-types";
import { Stack } from "@mui/material";
import { MasTable } from "./MasTable";
import { useNavigate, useParams } from "react-router";
import { parse, stringify } from "yaml";
import { useMasResources, deleteMasResource, createMasResource } from "@/api/apiCalls";
import { useQueryClient } from "@tanstack/react-query";

interface MasTablePropsWrapper {
  defaultHiddenColumns?: string[];
  title?: string;
}

export const MasTableWrapper = ({
  defaultHiddenColumns = [],
  title,
}: MasTablePropsWrapper) => {
  const navigate = useNavigate();
  const { library = "" } = useParams();
  const queryClient = useQueryClient();

  const { data: masResourceMap = {}, isLoading } = useMasResources(library);

  const masList = useMemo<MASManifest[]>(() => {
    return Object.values(masResourceMap)
      .map((entry) => {
        try {
          const doc = parse(entry.mas_yaml) as {
            kind?: string;
            metadata?: MASManifest["metadata"];
            spec?: MASManifest["spec"];
          };
          if (doc.kind === "Agent" && doc.metadata?.name) {
            return {
              ...doc,
              kind: "MAS",
              spec: doc.spec ?? {},
            } as MASManifest;
          }
          return doc as MASManifest;
        } catch {
          return null;
        }
      })
      .filter((m): m is MASManifest => m !== null && !!m.metadata?.name);
  }, [masResourceMap]);

  const handleMasClick = (mas: MASManifest) => {
    navigate(`/${library}/applications/${mas.metadata?.name}`);
  };

  const handleDelete = useCallback(
    async (names: string[]) => {
      await Promise.all(names.map((name) => deleteMasResource(library, name)));
      queryClient.invalidateQueries({ queryKey: ["mas-resources", library] });
    },
    [library, queryClient],
  );

  const handleDuplicate = useCallback(
    async (params: { masName: string; description: string; intent: string; sourceMasName: string }) => {
      const sourceEntry = masResourceMap[params.sourceMasName];
      if (!sourceEntry) {
        throw new Error(`Source application "${params.sourceMasName}" not found.`);
      }

      const masDoc = parse(sourceEntry.mas_yaml);
      masDoc.metadata.name = params.masName;
      if (params.description) {
        masDoc.metadata.description = params.description;
      } else {
        delete masDoc.metadata.description;
      }
      if (params.intent) {
        masDoc.intent = { summary: params.intent };
      } else {
        delete masDoc.intent;
      }
      if (masDoc.spec?.agents) {
        for (const agent of masDoc.spec.agents) {
          if (agent.ref) {
            agent.ref = agent.ref.replace(params.sourceMasName, params.masName);
          }
        }
      }

      await createMasResource({
        library,
        mas_name: params.masName,
        mas_yaml: stringify(masDoc),
        agents: sourceEntry.agents,
      });
      queryClient.invalidateQueries({ queryKey: ["mas-resources", library] });
    },
    [library, queryClient, masResourceMap],
  );

  return (
    <Stack direction="column" sx={{ gap: "8px", width: "100%" }}>
      <MasTable
        data={masList}
        isLoading={isLoading}
        isError={false}
        onMasClick={handleMasClick}
        onDelete={handleDelete}
        onDuplicate={handleDuplicate}
        defaultHiddenColumns={defaultHiddenColumns}
        title={title}
      />
    </Stack>
  );
};
