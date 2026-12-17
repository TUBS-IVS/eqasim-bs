package org.matsim.pt2matsim.mapping.networkRouter;
import java.util.ArrayDeque;
import java.util.HashSet;
import java.util.Set;
import org.matsim.api.core.v01.Coord;
import org.matsim.api.core.v01.Id;
import org.matsim.api.core.v01.network.Network;
import org.matsim.api.core.v01.network.Node;
import org.matsim.core.network.NetworkUtils;

/** Exercise the reachability filter independently of travel time and lane costs. */
public final class TestBusReachability {
  static boolean path(Node from, Node to, Set<String> modes) {
    var seen = new HashSet<Node>();
    var queue = new ArrayDeque<Node>();
    queue.add(from);
    while (!queue.isEmpty()) {
      Node n = queue.removeFirst();
      if (n == to) return true;
      if (!seen.add(n)) continue;
      for (var edge : n.getOutLinks().values()) {
        if (edge.getAllowedModes().stream().anyMatch(modes::contains)) queue.add(edge.getToNode());
      }
    }
    return false;
  }

  public static void main(String[] args) {
    Network net = NetworkUtils.createNetwork();
    Node[] nodes = new Node[9];
    for (int i = 0; i < nodes.length; ++i) {
      nodes[i] = net.getFactory().createNode(Id.createNodeId(i), new Coord(i, i));
      net.addNode(nodes[i]);
    }
    int id = 0;
    for (var ab : new int[][] {{0,1},{1,0},{0,2},{2,0},{3,0},{0,4},{5,6},{6,5},{6,7},{7,8},{4,3}}) {
      var link = net.getFactory().createLink(Id.createLinkId(++id), nodes[ab[0]], nodes[ab[1]]);
      link.setAllowedModes(Set.of(id == 11 ? "car" : "bus"));
      net.addLink(link);
    }
    int tests = 0;
    for (Set<String> modes : java.util.List.of(Set.of("bus"), Set.of("car", "bus"), Set.of("tram"))) {
      var reach = new BusReachability(net, modes);
      for (var from : nodes) {
        for (var to : nodes) {
          boolean rejected = reach.impossible(from.getId(), to.getId());
          if (rejected && path(from, to, modes)) throw new AssertionError("Rejected a legal path");
          tests++;
        }
      }
      if (!modes.contains("bus")) continue;
      if (!reach.impossible(nodes[0].getId(), nodes[5].getId())) throw new AssertionError("Island");
      if (reach.impossible(nodes[4].getId(), nodes[3].getId()) == modes.contains("car")) {
        throw new AssertionError("Direction or mode mismatch");
      }
    }
    System.out.println("PASS: " + tests + " directed pairs, including one-way and mixed permissions");
  }
}
