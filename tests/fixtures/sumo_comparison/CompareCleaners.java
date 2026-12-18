import java.util.List;
import java.util.Random;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;
import org.matsim.api.core.v01.Coord;
import org.matsim.api.core.v01.Id;
import org.matsim.api.core.v01.network.Network;
import org.matsim.core.network.NetworkUtils;
import org.matsim.core.network.algorithms.MultimodalNetworkCleaner;

/** Run once with each classpath. Include parallel links, loops, sparse IDs and tied components. */
public final class CompareCleaners {
  private static Network graph(int count) {
    var network = NetworkUtils.createNetwork();
    for (int i = 0; i < count; i++) {
      Id.createNodeId("unused-" + i);
      network.addNode(network.getFactory().createNode(Id.createNodeId(i), new Coord(i, i)));
    }
    return network;
  }

  private static void edge(Network network, int from, int to, Set<String> modes) {
    var nodes = network.getNodes();
    var link = network.getFactory().createLink(
        Id.createLinkId(network.getLinks().size()),
        nodes.get(Id.createNodeId(from)), nodes.get(Id.createNodeId(to)));
    link.setAllowedModes(modes);
    network.addLink(link);
  }

  private static void check(Network network, Set<String> modes, Set<String> extra) {
    var cleaner = new MultimodalNetworkCleaner(network);
    cleaner.run(modes, extra);
    var links = new TreeMap<String, Set<String>>();
    for (var link : network.getLinks().values()) {
      links.put(link.getId().toString(), new TreeSet<>(link.getAllowedModes()));
    }
    System.out.println("RESULT " + new TreeSet<>(network.getNodes().keySet()) + " " + links
        + " removed=" + new TreeSet<>(cleaner.getRemovedLinkIds())
        + " modified=" + new TreeSet<>(cleaner.getModifiedLinkIds()));
  }

  public static void main(String[] args) {
    var origin = MultimodalNetworkCleaner.class.getProtectionDomain().getCodeSource().getLocation();
    var local = CompareCleaners.class.getProtectionDomain().getCodeSource().getLocation();
    if (origin.equals(local) != Boolean.parseBoolean(args[0])) {
      throw new AssertionError("Unexpected cleaner on classpath");
    }
    var car = Set.of("car");
    var bus = Set.of("bus");
    var mixed = Set.of("car", "bus");
    for (int parallel = 0; parallel < 3; parallel++) {
      var net = graph(8);
      edge(net, 0, 1, car);
      edge(net, 1, 2, car);
      edge(net, 2, 0, car);
      edge(net, 2, 3, mixed);
      edge(net, 3, 4, car);
      edge(net, 4, 3, car);
      for (int i = 0; i < parallel; i++) {
        edge(net, 4, 3, mixed);
      }
      edge(net, 5, 5, car);
      edge(net, 6, 7, car);
      check(net, car, Set.of());
    }
    var random = new Random(1234);
    var choices = List.of(car, bus, mixed, Set.of("bike"));
    for (int test = 0; test < 120; test++) {
      var net = graph(14);
      for (int i = 0; i < test % 48; i++) {
        edge(net, random.nextInt(14), random.nextInt(14), choices.get(random.nextInt(4)));
      }
      check(net, test % 3 == 0 ? mixed : car, test % 3 == 1 ? bus : Set.of());
    }
  }
}
