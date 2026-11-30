import { defineRailway, project, service } from "railway/iac";
// This repository manages only its own resources in the environment. Other
// repositories export their own partial name.
// See https://docs.railway.com/infrastructure-as-code#multi-repo-projects
export const partial = "pokerthon";
export default defineRailway(() => {
  const pokerthon = service("pokerthon", {
    build: { buildEnvironment: "V3", builder: "dockerfile", dockerfilePath: "Dockerfile" },
    healthcheck: "/health",
    healthcheckTimeout: 120,
    replicas: { "asia-southeast1-eqsg3a": 1 },
    domains: ["pokerthon.studioliq.com"],
  });

  return project("pokerthon", {
    variables: { managed: false },
    resources: [pokerthon],
  });
});
