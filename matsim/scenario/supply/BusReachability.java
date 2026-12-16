package org.matsim.pt2matsim.mapping.networkRouter;
import java.util.ArrayDeque;
import java.util.BitSet;
import java.util.Collections;
import java.util.Set;
import org.matsim.api.core.v01.Id;
import org.matsim.api.core.v01.network.Network;
import org.matsim.api.core.v01.network.Node;

/** Proves that some directed paths cannot exist. All other queries go to the original router. */
final class BusReachability {
  private final BitSet fromHub;
  private final BitSet toHub;

  BusReachability(Network network, Set<String> modes) {
    // The choice of hub only affects the fraction of impossible paths recognized.
    Node hub = null;
    int best = -1;
    for (var link : network.getLinks().values()) {
      if (Collections.disjoint(modes, link.getAllowedModes())) continue;
      Node node = link.getFromNode();
      int degree = Math.min(node.getInLinks().size(), node.getOutLinks().size());
      if (degree > best) {
        best = degree;
        hub = node;
      }
    }
    fromHub = visit(hub, modes, true);
    toHub = visit(hub, modes, false);
  }

  private static BitSet visit(Node hub, Set<String> modes, boolean forward) {
    BitSet seen = new BitSet();
    if (hub == null) return seen;
    var queue = new ArrayDeque<Node>();
    seen.set(hub.getId().index());
    queue.add(hub);
    while (!queue.isEmpty()) {
      Node n = queue.removeFirst();
      var links = forward ? n.getOutLinks() : n.getInLinks();
      for (var link : links.values()) {
        if (Collections.disjoint(modes, link.getAllowedModes())) continue;
        Node next = forward ? link.getToNode() : link.getFromNode();
        int i = next.getId().index();
        if (!seen.get(i)) {
          seen.set(i);
          queue.add(next);
        }
      }
    }
    return seen;
  }

  boolean impossible(Id<Node> from, Id<Node> to) {
    // If from -> to exists, then hub -> from implies hub -> to,
    // and to -> hub implies from -> hub, including on one-way streets.
    return (fromHub.get(from.index()) && !fromHub.get(to.index()))
        || (toHub.get(to.index()) && !toHub.get(from.index()));
  }
}
