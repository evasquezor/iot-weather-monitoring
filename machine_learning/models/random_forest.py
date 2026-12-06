from sklearn.ensemble import RandomForestRegressor

def create_rfregressor():
    """
    Create a Random Forest Regressor model.

    Returns:
        RandomForestRegressor: A Random Forest Regressor model.
    """
    return RandomForestRegressor(n_estimators=100, max_depth=10, random_state=42, n_jobs=-1)