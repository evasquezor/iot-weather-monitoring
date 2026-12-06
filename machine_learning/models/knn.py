from sklearn.neighbors import KNeighborsRegressor


def create_knnregressor(type_used):
    """
    Create a K-Nearest Neighbors Regressor model.

    Returns:
        KNeighborsRegressor: A K-Nearest Neighbors Regressor model.
    """
    if type_used == "esp32":
        return KNeighborsRegressor(n_neighbors=480, weights="uniform", p=1, n_jobs=-1)
    return KNeighborsRegressor(n_neighbors=25, weights="distance", p=2, n_jobs=-1)
