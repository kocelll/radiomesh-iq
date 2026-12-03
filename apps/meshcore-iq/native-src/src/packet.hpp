#pragma once
#include <QByteArray>
#include <QJsonObject>
#include <QStringList>
struct MeshHeader {
    bool valid=false,hasRegion=false;
    int payloadType=0,routeType=0;
    quint16 scope=0,transport2=0;
    QStringList path;
    QByteArray payload;
};
MeshHeader meshHeader(const QString& rawHex);
class RegionResolver {
public:
    explicit RegionResolver(QStringList names);
    QJsonObject enrich(QJsonObject record)const;
    static QString label(const QJsonObject& record);
private:
    struct Candidate{QString name;QByteArray key;};
    QList<Candidate> candidates_;
};
QStringList publicRegionNames();
