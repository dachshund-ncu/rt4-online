// Link directly to the Desktop loader. Supply extracted FITS paths, never the sidecar.
#include "data/spectral_container.h"
#include <iostream>

int main(int argc, char **argv)
{
    spectral_container data;
    try {
        data.load(std::vector<std::string>(argv + 1, argv + argc));
        for (std::size_t i = 0; i < data.size(); ++i)
            std::cout << data.observation(i).filename << '\n';
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
