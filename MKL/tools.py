#!/usr/bin/env python

import jkl

class StatefulGetBack:
    def __init__(self, target: jkl.Namespace, role, image="quay.io/pwright/getback:latest"):

        self.target = target
        self.role = role
        self.image = image  
    
        stateful = f"""
            apiVersion: apps/v1
            kind: StatefulSet
            metadata:
                name: {role}
                namespace: {target.name}
                labels:
                    app: getback
                    role: {role}
            spec:
                serviceName: {role}
                replicas: 1
                selector:
                    matchLabels:
                        app: getback
                        role: {role}
                template:
                    metadata:
                        labels:
                            app: getback
                            role: {role}
                    spec:
                        containers:
                        - name: getback
                          image: {image}
                          command: ["python", "-m", "getback"]
                          ports:
                          - containerPort: 9091
                            name: http
                            protocol: TCP
                          - containerPort: 9092
                            name: tcp
                            protocol: TCP
                          - containerPort: 9093
                            name: dashboard
                            protocol: TCP
                          env:
                          - name: HTTP_PORT
                            value: "9091"
                          - name: TCP_PORT
                            value: "9092"
                          - name: DASHBOARD_PORT
                            value: "9093"
                          - name: HOST
                            value: "0.0.0.0"
                          - name: LOG_LEVEL
                            value: "INFO"
                          - name: BACKEND_HOST
                            value: "getback"
                          resources:
                            requests:
                              memory: "64Mi"
                              cpu: "100m"
                            limits:
                              memory: "128Mi"
                              cpu: "200m"
                          livenessProbe:
                            httpGet:
                              path: /health
                              port: 9091
                            initialDelaySeconds: 5
                            periodSeconds: 10
                            timeoutSeconds: 2
                            failureThreshold: 3
                          readinessProbe:
                            httpGet:
                              path: /health
                              port: 9091
                            initialDelaySeconds: 3
                            periodSeconds: 5
                            timeoutSeconds: 2
                            failureThreshold: 2
"""
        jkl.kubectl(target, "apply", file_contents=stateful, print_output="error", print_command="no_heredoc")
