// imports linear.yaml as raw text via Vite's ?raw
import linearYaml from "./linear.yaml?raw";
import singleAgentYaml from "./single-agent.yaml?raw";
import moderatorYaml from "./moderator.yaml?raw";

export const nameToMas = {
  "trip-planner-linear": linearYaml,
  "trip-planner-single": singleAgentYaml,
  "trip-planner-moderator": moderatorYaml,
};
