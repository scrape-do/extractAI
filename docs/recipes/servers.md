# Servers

Any Linux server will do. For one page type, take 4 processor cores and 8 GB of memory, for two 10 GB.
[What more types need](../how-it-works.md#how-much-memory-it-uses)

## Run it as a service

Install extractAI as your normal user, then create a file for its secrets that only root can read:

```bash
sudo install -m 600 /dev/null /etc/extractai.env
sudo nano /etc/extractai.env
```

```
EXTRACTAI_API_KEY=a long random text
SCRAPE_DO_TOKEN=your token
```

Then `/etc/systemd/system/extractai.service`, with your user name in both places:

```ini
[Unit]
Description=extractAI
After=network-online.target
Wants=network-online.target

[Service]
User=ana
ExecStart=/home/ana/.local/bin/extractai serve
EnvironmentFile=/etc/extractai.env
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now extractai
curl http://127.0.0.1:8080/healthz
```

Or use [Docker](../docker.md), which restarts it by itself.

## Reach it from outside, with HTTPS

Keep extractAI on `127.0.0.1` and put a web server in front of it. With [Caddy](https://caddyserver.com), this is the whole
configuration, certificate included:

```
extractai.example.com {
	reverse_proxy 127.0.0.1:8080 {
		header_up Host 127.0.0.1
	}
}
```

Always set `EXTRACTAI_API_KEY` when others can reach the service. Callers then send `Authorization: Bearer <key>`.

## Kubernetes

One copy with its models on a volume:

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: extractai
spec:
  replicas: 1
  strategy: { type: Recreate }
  selector:
    matchLabels: { app: extractai }
  template:
    metadata:
      labels: { app: extractai }
    spec:
      securityContext: { fsGroup: 10001 }
      containers:
        - name: extractai
          image: ghcr.io/scrape-do/extractai:1
          ports: [{ containerPort: 8080 }]
          env:
            - { name: EXTRACTAI_TYPES, value: "product,article" }
          envFrom:
            - secretRef: { name: extractai }
          resources:
            requests: { cpu: "4", memory: 10Gi }
            limits: { memory: 10Gi }
          readinessProbe:
            httpGet: { path: /healthz, port: 8080 }
          volumeMounts:
            - { name: data, mountPath: /data }
      volumes:
        - name: data
          persistentVolumeClaim: { claimName: extractai }
---
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: extractai
spec:
  accessModes: [ReadWriteOnce]
  resources:
    requests: { storage: 10Gi }
---
apiVersion: v1
kind: Service
metadata:
  name: extractai
spec:
  selector: { app: extractai }
  ports: [{ port: 8080 }]
```

```bash
kubectl create secret generic extractai \
  --from-literal=EXTRACTAI_API_KEY="a long random text" --from-literal=SCRAPE_DO_TOKEN="your token"
kubectl apply -f extractai.yaml
```

The first start downloads the models, so the pod needs a few minutes until it is ready.

## More pages per second

- A GPU helps most: it reads each page about ten times faster, and pages of different types at the same time.
- Without a GPU, run a second copy on a second computer and share the pages between them.
- Name the page type when you know it. That saves the detector's turn on every page.
