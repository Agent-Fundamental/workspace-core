import { defineRailway, project, service, volume } from "railway/iac";

export const partial = "workspace-web";

export default defineRailway(() => {
  const region = "asia-southeast1-eqsg3a";
  const data = volume("workspace-web-volume", { region, sizeMB: 5000 });
  const web = service("workspace-web", {
    build: { builder: "DOCKERFILE", dockerfilePath: "Dockerfile" },
    healthcheck: "/health",
    healthcheckTimeout: 60,
    replicas: { [region]: 1 },
    deploy: { restartPolicyType: "ON_FAILURE", restartPolicyMaxRetries: 3 },
    volumeMounts: { "/data": data },
  });

  return project("workspace-hub", {
    variables: { managed: false },
    resources: [web, data],
  });
});
