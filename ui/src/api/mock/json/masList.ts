import type { MASManifest } from "@/types/mas-types";

export const masList: MASManifest[] = [
  {
    apiVersion: "mas/v1",
    kind: "MAS",
    metadata: {
      name: "trip-planner-single",
      description:
        "Collapse the MAS to a single generalist agent with all tools and skills. No delegation — one agent handles the entire request. Useful as a baseline to compare against multi-agent topologies.",
    },
    spec: {
      agents: [
        {
          id: "generalist",
          ref: "apps/trip-planner/agents/generalist/agent.yaml",
        },
      ],
      workflow: {
        type: "single",
        entry: "generalist",
        nodes: [{ id: "generalist" }],
      },
    },
  },
  {
    apiVersion: "mas/v1",
    kind: "MAS",
    metadata: {
      name: "trip-planner-linear",
      description:
        "Sequential pipeline topology — no moderator, no LLM routing. An automaton walks through each specialist in a fixed order (schedule → itinerary → concierge), passing accumulated context from one agent to the next.",
    },
    spec: {
      agents: [
        {
          id: "schedule_agent",
          ref: "apps/trip-planner/agents/schedule-agent/agent.yaml",
        },
        {
          id: "itinerary_agent",
          ref: "apps/trip-planner/agents/itinerary-agent/agent.yaml",
        },
        {
          id: "concierge_agent",
          ref: "apps/trip-planner/agents/concierge-agent/agent.yaml",
        },
      ],
      workflow: {
        type: "sequential",
        entry: "schedule_agent",
        edges: [
          { from: "schedule_agent", to: ["itinerary_agent"] },
          { from: "itinerary_agent", to: ["concierge_agent"] },
        ],
      },
    },
  },
  {
    apiVersion: "mas/v1",
    kind: "MAS",
    metadata: {
      name: "trip-planner-moderator",
      description:
        "Moderator-broker topology — moderator orchestrates 3 specialists dynamically. The canonical trip planner configuration.",
    },
    spec: {
      agents: [
        {
          id: "moderator",
          ref: "apps/trip-planner/agents/moderator/agent.yaml",
        },
        {
          id: "schedule_agent",
          ref: "apps/trip-planner/agents/schedule-agent/agent.yaml",
        },
        {
          id: "itinerary_agent",
          ref: "apps/trip-planner/agents/itinerary-agent/agent.yaml",
        },
        {
          id: "concierge_agent",
          ref: "apps/trip-planner/agents/concierge-agent/agent.yaml",
        },
      ],
      workflow: {
        type: "dynamic",
        entry: "moderator",
        nodes: [
          {
            id: "moderator",
            delegates_to: [
              "schedule_agent",
              "itinerary_agent",
              "concierge_agent",
            ],
          },
          { id: "schedule_agent" },
          { id: "itinerary_agent" },
          { id: "concierge_agent" },
        ],
      },
    },
  },
];
