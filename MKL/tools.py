#!/usr/bin/env python


import json
import time
import requests
import datetime
import textwrap
import numpy as np
from scipy.stats import chisquare

import jkl

class StatefulGetBack:
    def __init__(self, target: jkl.Namespace, role, image="quay.io/pwright/getback:latest", connector=True):

        self.target = target
        self.role = role
        self.image = image  
    
        stateful = f"""
            ---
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
            ---
            apiVersion: v1
            kind: Service
            metadata:
                name: get-back-dashboard
            spec:
                selector:
                    statefulset.kubernetes.io/pod-name: {role}-0
                ports:
                    - port: 9093
                      targetPort: 9093
            ---
            apiVersion: route.openshift.io/v1
            kind: Route
            metadata:
                name: get-back-dashboard
            spec:
                to:
                    kind: Service
                    name: get-back-dashboard
                port:
                    targetPort: 9093
"""
        jkl.kubectl(target, "apply", file_contents=stateful, print_output="error", print_command="no_heredoc")
        out, as_yaml = jkl.KubeResource(
            target, 
            "route", 
            "get-back-dashboard",
        ).wait(
            conditions = {
                "status.ingress[0].conditions[? type == 'Admitted'].status | [0]": "True",
            }
        )
        self.route = "http://" + as_yaml["status"]["ingress"][0]["host"]

        if connector:
            jkl.Connector(
                target, 
                f"{role}", 
                9092, 
                selector="app=getback"
            )
            # No wait here; if no listeners, it won't get in Ready

    def post (self, path, checked=True, verbose=True, **kwargs):
        url = f"{self.route}/{path}"

        if verbose:
            print (f"Calling {url} with arguments\n{kwargs}")
        resp = requests.post(
            url,
            **kwargs
        )
        if verbose:
            print (f"Received response {resp.status_code} with contents")

        try:
            body = json.dumps(resp.json(), indent=2)
        except:
            body = resp.text
        
        if verbose:
            print (textwrap.indent(body, "  "))
        
        if checked:
            resp.raise_for_status()

        return resp.json()

    def get (self, path, checked=True, verbose=True, **kwargs):
        url = f"{self.route}/{path}"

        if verbose:
            print (f"Calling {url} with arguments\n{kwargs}")
        resp = requests.get(
            url,
            **kwargs
        )
        if verbose:
            print (f"Received response {resp.status_code} with contents")

        try:
            body = json.dumps(resp.json(), indent=2)
        except:
            body = resp.text
        
        if verbose:
            print (textwrap.indent(body, "  "))
        
        if checked:
            resp.raise_for_status()

        return resp.json()  
    
    def reset(self, close_all=True, verbose=True):
        """
        Calls /api/distribution/reset to reset the statistics.

        By default, first calls self.close_all()
        """

        if close_all:
            self.close_all(verbose=verbose)

        return self.post("/api/distribution/reset", verbose=verbose)


    def close_all(self, verbose=True):
        """
        Calls /api/connections/close-all to close all persistent TCP connections
        """

        return self.post("api/connections/close-all", verbose=verbose)

    def tcp (self, backend, amount, command="immediate", verbose=True):
        """
        Calls /api/request/tcp
        """
        payload = {
                "backend": backend,
                "amount": amount,
                "command": command,
        }
        return self.post(
            "/api/request/tcp",
            data = json.dumps(payload),
            verbose=verbose, 
        )
    
    def distribution (self, verbose=True):

        return self.get ("/api/distribution", verbose=verbose)

    def test (self, backend, expectation, amount=10, proto="tcp", timeout=180, min_req: int=1000, delay=0.1, confidence = 0.99, **kwargs):
        """
        Use self.tcp() or self.http(), and verify distribution until
        the confidence level is reached or the timeout is reached.

        The test fist resets the distribution statistics.
        """

        print (f"Testing distribution with {amount=}, {proto=}, {backend=}, {expectation=}, {confidence=}")

        self.reset(close_all=True, verbose=False)
        start = datetime.datetime.now()
        cycle = 0
        step = min_req // 10
        previous_p = None
        while True:
            cycle += 1
            now = datetime.datetime.now()
            if (now - start).total_seconds() > timeout:
                print ("Timeout reached")
                break

            if proto == "tcp":
                self.tcp (backend, amount, verbose=False, **kwargs)
            elif proto == "http":
                pass
                #self.http (backend, min_req)
            else:
                raise NotImplementedError (f"Test for protocol {proto} not yet implemetned")

            dist = self.distribution(verbose=False)
            converging = False
            try:
                chi, p, ok = self.check_distribution(expectation, dist)

                if (cycle*amount) % step == 0:
                    if previous_p is None:
                        status = ""
                    else:
                        if p > previous_p:
                            status = "(converging)"
                            converging = True
                        else:
                            status = "(diverging)"
                            converging = False
                    previous_p = p
                    print (f"\nCycle {cycle}, chi2: {chi:7.2f}, p: {p:6.4g}, ok: {ok} {status}")
                    print (json.dumps(dist, indent=2))
                else:
                    print (".", end="")
                if ok and converging and (cycle*amount > min_req):    
                    return dist                    
            except NonZero:
                self.reset(close_all=True)
            time.sleep(delay)
        


    def check_distribution (self, expected, current = None, confidence=0.99, verbose=False):
        some_count = 0
        total = 0
        observed_counts = []
        expected_counts = []

        if current is None:
            current = self.distribution(verbose=False)
        for backend in expected:
            if expected[backend] > 0:
                some_count += 1
                total += expected[backend]
            elif ( expected[backend] == 0 and 
                   backend in current["distribution"] and
                   current["distribution"][backend]["count"] > 0 
            ):
                raise NonZero (f"Backend {backend} has non-zero count in current distribution")
        for backend in expected:
            try:
                observed = current["distribution"][backend]["count"]
            except KeyError:
                observed = 0
            observed_counts.append (observed)
            expected_counts.append (expected[backend]/total * current["total"])

        observed_counts = np.array(observed_counts)
        expected_counts = np.array(expected_counts)

        chi_stat, p_value = chisquare(f_obs=observed_counts, f_exp=expected_counts)

        if verbose:
            print(f"Chi-Squared Statistic: {chi_stat:.2f}")
            print(f"P-value: {p_value:.5f}")

            if p_value < (1 - confidence):
                print("\u274c FAIL: The distribution does NOT match the configuration (99% confidence).")
            else:
                print("\u2705 PASS: The distribution matches the configuration.")            

        return chi_stat, p_value, p_value >= (1 - confidence)
        
        
    
class NonZero (Exception):
    pass

class ExpectationNotReached (Exception):
    pass