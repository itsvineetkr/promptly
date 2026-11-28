import axios from "axios";

const API = axios.create({
  baseURL: import.meta.env.PROD
    ? "/api/v1"
    : "https://promptlyback.vineetkr.me/api/v1",
});

export const setAuthToken = (token) => {
  if (token) {
    API.defaults.headers.common["Authorization"] = `Bearer ${token}`;
  } else {
    delete API.defaults.headers.common["Authorization"];
  }
};

export default API;