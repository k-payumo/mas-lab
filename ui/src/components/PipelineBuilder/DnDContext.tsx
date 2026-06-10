import { createContext, useContext, useState, type ReactNode } from "react";
import type { DnDPipelineNodeType } from "./types";

type DnDContextType = [DnDPipelineNodeType, (type: DnDPipelineNodeType) => void];

const DnDContext = createContext<DnDContextType>([null, () => {}]);

export function DnDProvider({ children }: { children: ReactNode }) {
  const [type, setType] = useState<DnDPipelineNodeType>(null);
  return (
    <DnDContext.Provider value={[type, setType]}>
      {children}
    </DnDContext.Provider>
  );
}

export function useDnD() {
  return useContext(DnDContext);
}
