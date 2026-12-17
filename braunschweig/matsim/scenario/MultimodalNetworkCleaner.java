package org.matsim.core.network.algorithms;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import org.matsim.api.core.v01.Id;
import org.matsim.api.core.v01.IdSet;
import org.matsim.api.core.v01.network.Link;
import org.matsim.api.core.v01.network.Network;
import org.matsim.api.core.v01.network.Node;

/**
 * Import-only implementation of the MATSim 2026w12 cleaner API. The SUMO converter calls
 * this class internally, with no factory hook. Only the converter JVM sees it. MATSim
 * still expands and collapses the turn-restriction graph around each call.
 */
public final class MultimodalNetworkCleaner {
  private final Network network;
  private final Set<Id<Link>> removed = new IdSet<>(Link.class);
  private final Set<Id<Link>> modified = new IdSet<>(Link.class);

  public MultimodalNetworkCleaner(Network network) {
    this.network = network;
  }

  public Set<Id<Link>> getRemovedLinkIds() {
    return removed;
  }

  public Set<Id<Link>> getModifiedLinkIds() {
    return modified;
  }

  public void run(Set<String> modes) {
    run(modes, Set.of());
  }

  public void run(Set<String> cleaningModes, Set<String> connectivityModes) {
    long start = System.nanoTime();
    var modes = new HashSet<>(cleaningModes);
    modes.addAll(connectivityModes);
    var links = new ArrayList<>(network.getLinks().values());
    int[] component = components(links, modes);
    int[] sizes = new int[component.length];
    for (Link link : links) {
      int id = internalComponent(link, component, modes);
      if (id >= 0) {
        sizes[id]++;
      }
    }

    // MATSim compares link counts. For a tie it keeps the first cluster visited
    // in the original network's link order, independent of DFS discovery order.
    int winner = -1;
    for (Link link : links) {
      int id = internalComponent(link, component, modes);
      if (id >= 0 && (winner < 0 || sizes[id] > sizes[winner])) {
        winner = id;
      }
    }
    for (Link link : links) {
      if (winner < 0 || internalComponent(link, component, modes) != winner) {
        removeModes(link, cleaningModes);
      }
    }
    System.out.printf("SUMO_SCC %s %d %d %d%n", cleaningModes, links.size(),
        winner < 0 ? 0 : sizes[winner], (System.nanoTime() - start) / 1_000_000);
  }

  private void removeModes(Link link, Set<String> cleaningModes) {
    var keep = new HashSet<>(link.getAllowedModes());
    keep.removeAll(cleaningModes);
    link.setAllowedModes(keep);
    if (keep.isEmpty()) {
      network.removeLink(link.getId());
      removeIfIsolated(link.getFromNode());
      removeIfIsolated(link.getToNode());
      removed.add(link.getId());
    } else {
      // Match the reference cleaner's bookkeeping, including other modes.
      modified.add(link.getId());
    }
  }

  private void removeIfIsolated(Node node) {
    if (node.getInLinks().isEmpty() && node.getOutLinks().isEmpty()) {
      network.removeNode(node.getId());
    }
  }

  private static int internalComponent(Link link, int[] component, Set<String> modes) {
    int source = component[link.getFromNode().getId().index()];
    int target = component[link.getToNode().getId().index()];
    return source == target && !Collections.disjoint(modes, link.getAllowedModes()) ? source : -1;
  }

  /** Iterative Kosaraju traversal. Use primitive adjacency arrays and no recursion on long roads. */
  private static int[] components(List<? extends Link> links, Set<String> modes) {
    // Id indices can have gaps after earlier cleaning passes.
    int n = Id.getNumberOfIds(Node.class);
    int[] out = new int[n + 1];
    int[] in = new int[n + 1];
    for (Link link : links) {
      if (!Collections.disjoint(modes, link.getAllowedModes())) {
        out[link.getFromNode().getId().index()]++;
        in[link.getToNode().getId().index()]++;
      }
    }
    // Fill each adjacency range backwards, leaving its start offset in place.
    for (int i = 1; i <= n; i++) {
      out[i] += out[i - 1];
      in[i] += in[i - 1];
    }
    int[] forward = new int[out[n]];
    int[] reverse = new int[in[n]];
    for (Link link : links) {
      if (!Collections.disjoint(modes, link.getAllowedModes())) {
        int from = link.getFromNode().getId().index();
        int to = link.getToNode().getId().index();
        forward[--out[from]] = to;
        reverse[--in[to]] = from;
      }
    }

    int[] stack = new int[n];
    int[] order = new int[n];
    int[] cursor = new int[n];
    Arrays.fill(cursor, -1);
    int done = 0;
    for (int root = 0; root < n; root++) {
      if (cursor[root] != -1) {
        continue;
      }
      int top = 0;
      stack[top++] = root;
      cursor[root] = out[root];
      while (top > 0) {
        int node = stack[top - 1];
        if (cursor[node] == out[node + 1]) {
          order[done++] = node;
          top--;
        } else {
          int next = forward[cursor[node]++];
          if (cursor[next] == -1) {
            cursor[next] = out[next];
            stack[top++] = next;
          }
        }
      }
    }

    // In reverse finishing order each reverse search visits exactly one new component.
    int[] component = new int[n];
    Arrays.fill(component, -1);
    while (done > 0) {
      int root = order[--done];
      if (component[root] != -1) {
        continue;
      }
      int top = 0;
      stack[top++] = root;
      component[root] = root;
      while (top > 0) {
        int node = stack[--top];
        for (int i = in[node]; i < in[node + 1]; i++) {
          int next = reverse[i];
          if (component[next] == -1) {
            component[next] = root;
            stack[top++] = next;
          }
        }
      }
    }
    return component;
  }
}
