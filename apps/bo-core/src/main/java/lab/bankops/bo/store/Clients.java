package lab.bankops.bo.store;

import java.util.Optional;

public interface Clients {

    /** Finds the client that owns an unrevoked API token with this SHA-256. */
    Optional<Client> findByToken(byte[] tokenSha256);
}
